import hashlib
import io
import logging
import re
from collections import Counter
from dataclasses import dataclass, replace
from functools import cache
from itertools import accumulate, pairwise
from statistics import median
from typing import Any

import pdfplumber
from pdfminer.pdfdocument import PDFEncryptionError
from pdfminer.pdftypes import resolve1

from atrio_worker.ingestion.document import (
    Block,
    BlockKind,
    Document,
    Doubt,
    Page,
    Refusal,
    RefusedFile,
    RefusedTable,
    Skipped,
    SkipReason,
)
from atrio_worker.ingestion.patterns import ARTICLE, ITEM_START, LONE_LABEL, NAMED_HEADING
from atrio_worker.ingestion.tables import (
    PARAGRAPH_GAP,
    BorderedCell,
    Line,
    find_tables,
    has_split_word,
    make_lines,
    may_be_split,
)

# Os avisos dos leitores podem citar o conteúdo do arquivo.
for _library in ("pdfminer", "pdfplumber", "pypdfium2"):
    logging.getLogger(_library).setLevel(logging.CRITICAL + 1)

MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 200
# Com o padrão (3), palavras de colunas muito próximas saem grudadas.
X_TOLERANCE = 1.5

FOOTER = re.compile(r"^(?P<name>(?:.*\s)?)Página (?P<number>\d+)(?: de \d+)?$")
FOOTER_ZONE = 0.92
# Parte da folha, no alto e no pé, onde pode haver timbre ou rodapé de várias linhas.
PAPER_EDGE = 1 / 6
# Numeração da folha depois de trocar cada número por "#": "Folha #", "#/#", "- # -".
PAGE_NUMBER = re.compile(
    r"\b(?:p[áa]g(?:ina|\.)?|folha|fls?\.?) *#|# ?/ ?#$|^[\u2013\s-]*#(?: de #)?[\u2013\s-]*$", re.IGNORECASE
)
TITLE_SCALE = 1.2
# Sem parágrafo quebrado para medir a margem direita, parte da largura que uma linha cheia ocupa.
UNMEASURED_LINE = 2 / 3

# Depois do número, a frase segue em minúscula: "Art. 9 da Lei", "Art. 9 § 2º", "Art. 9 - inciso II".
CITED = re.compile(rf"{ARTICLE.pattern}[.\d]*\s*(?:[\u2013\u2014-]\s*)?[a-zà-ú,;)§]")
# Palavras que anunciam um número: o que vem na linha de baixo é a citação.
ANNOUNCES_NUMBER = re.compile(r"\b(?:cl[áa]usulas?|(?:sub)?ite(?:m|ns)|artigos?)$", re.IGNORECASE)
FINISHED = re.compile(r"(?:[.:;?!][\"'”)]*|[;,] (?:e|ou))$")
# Palavras que pedem complemento: a frase continua mesmo que a linha seja curta.
OPEN_WORDS = frozenset(
    {
        "a",
        "à",
        "ao",
        "aos",
        "as",
        "às",
        "com",
        "conforme",
        "da",
        "das",
        "de",
        "do",
        "dos",
        "e",
        "em",
        "na",
        "nas",
        "no",
        "nos",
        "o",
        "os",
        "ou",
        "para",
        "pela",
        "pelas",
        "pelo",
        "pelos",
        "por",
        "que",
        "segundo",
        "um",
        "uma",
    }
)
MONTHS = "janeiro|fevereiro|março|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
ROLE = re.compile(
    r"\b(?:s[íi]ndic[oa]|presidente|secret[áa]ri[oa]|gerente|administradora?|engenheir[oa])\b"
    r"(?: (?:geral|civil|eletricista)\b| d[aeo]s? [a-zà-ú]+)?",
    re.IGNORECASE,
)
# Os formatos abaixo leem o texto com cada cargo trocado por "#".
WORD = r"(?:#|[A-ZÀ-Ú][\w.&/'-]*)"
NEXT_WORD = rf"(?: (?:(?:d[aeo]s?|e) )?{WORD})"
PLACE = rf"{WORD}{NEXT_WORD}*"
FULL_NAME = rf"{WORD}{NEXT_WORD}+"
NAMES = rf"{WORD}(?:(?:,| [\u2013\u2014-])? (?:(?:d[aeo]s?|e) )?{WORD})*"
APPROVAL = r"(?:Aprovad|Assinad)[oa] [^.;:\d]*\d+ d[aeo]s \d+(?: \w+){1,2}(?:, conforme [^.;:]*)?"
PLACE_AND_DATE = rf"{PLACE}, \d{{1,2}}º? de (?:{MONTHS}) de \d{{4}}(?:\.? (?:{APPROVAL}|{NAMES}))?"
SIGNATURE = rf"{FULL_NAME}(?:,| [\u2013\u2014-]) #(?:(?:,| [\u2013\u2014-])? {NAMES})?"
APPROVED_BY = rf"(?:Aprovad|Assinad)[oa] por {FULL_NAME}(?:, {NAMES})?"
SIGNING_LINE = rf"_{{5,}}(?: {NAMES})?"
CLOSING_START = re.compile(rf"(?:{PLACE_AND_DATE}|{SIGNATURE}|{APPROVED_BY}|{SIGNING_LINE})\.?")
CLOSING_REST = re.compile(rf"(?:{APPROVAL}|{NAMES})\.?")


@dataclass(frozen=True)
class _Element:
    kind: BlockKind
    text: str
    top: float
    bottom: float
    size: float = 0
    rows: tuple[tuple[str, ...], ...] = ()
    right: float = 0
    first_word: float = 0
    # Timbre ou rodapé, repetido na mesma altura de outra página.
    repeated: bool = False
    raw_line: dict[str, Any] | None = None
    row_pages: tuple[int, ...] = ()
    source_text: str = ""
    doubts: tuple[Doubt, ...] = ()


def read_pdf(content: bytes) -> Document:
    if not content:
        raise RefusedFile(Refusal.EMPTY)
    if len(content) > MAX_BYTES:
        raise RefusedFile(Refusal.TOO_LARGE)
    if b"%PDF-" not in content[:1024]:
        raise RefusedFile(Refusal.NOT_PDF)
    try:
        return _read(content)
    except RefusedFile:
        raise
    except Exception as error:
        # Uma falha do leitor neste arquivo não pode derrubar os próximos.
        cause = error.args[0] if error.args else None
        encrypted = isinstance(cause, PDFEncryptionError)
        raise RefusedFile(Refusal.ENCRYPTED if encrypted else Refusal.CORRUPTED) from error


def _read(content: bytes) -> Document:
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        # O leitor recupera parte de um arquivo cortado sem avisar.
        if b"%%EOF" not in content[-1024:]:
            raise RefusedFile(Refusal.CORRUPTED)
        declared: Any = resolve1(resolve1(pdf.doc.catalog["Pages"])["Count"])
        if declared > MAX_PAGES or len(pdf.pages) > MAX_PAGES:
            raise RefusedFile(Refusal.TOO_MANY_PAGES)
        if declared != len(pdf.pages):
            raise RefusedFile(Refusal.CORRUPTED)

        body_size = _body_size(pdf.pages)
        pages: list[Page] = []
        blocks: list[Block] = []
        skipped: list[Skipped] = []
        parts = [_split(page) for page in pdf.pages]
        _drop_footers(pdf.pages, [lines for _, lines in parts])
        heights = [page.height for page in pdf.pages]
        elements = _mark_repeated(
            [
                _elements(page, tables, lines, body_size)
                for page, (tables, lines) in zip(pdf.pages, parts, strict=True)
            ],
            heights,
        )
        elements, refused = _borderless_tables(elements, pdf.pages)
        elements = _join_tables(elements, heights)
        with_rows = {number for page in elements for element in page for number in element.row_pages}
        margin = _right_margin(elements, pdf.pages[0].width if pdf.pages else 0)
        layout = [_group(page_elements, margin) for page_elements in elements]
        flow = [group for groups in layout for group in groups if not group[0].repeated]
        closing = _closing_start(flow, margin)
        position = 0
        article: str | None = None
        for number, (page, groups) in enumerate(zip(pdf.pages, layout, strict=True), start=1):
            pages.append(Page(number, page.extract_text(x_tolerance=X_TOLERANCE)))
            for group in groups:
                first, text = group[0], _text(group)
                if not first.repeated:
                    found = ARTICLE.match(text) if first.kind != "table" else None
                    if found:
                        if position == 0 or not _is_open(flow[position - 1], first, margin):
                            article = found["label"]
                    elif position >= closing or (
                        first.kind in ("title", "heading") and not _is_subject(flow, position)
                    ):
                        article = None
                    position += 1
                blocks.append(
                    Block(
                        first.kind,
                        text,
                        number,
                        len(blocks),
                        article,
                        first.repeated,
                        first.rows,
                        first.row_pages,
                        first.source_text,
                        first.doubts,
                        _breaks(group),
                    )
                )

            has_image = bool(page.images)
            if not groups and number not in with_rows:
                reason = SkipReason.ONLY_IMAGE if has_image else SkipReason.NO_TEXT
                skipped.append(Skipped(number, reason))
            elif has_image:
                skipped.append(Skipped(number, SkipReason.UNREAD_IMAGE))

    if not blocks:
        raise RefusedFile(Refusal.NO_TEXT)
    return Document(
        hashlib.sha256(content).hexdigest(), tuple(pages), tuple(blocks), tuple(skipped), tuple(refused)
    )


def _is_subject(flow: list[list[_Element]], position: int) -> bool:
    """Diz se o título está entre os que nomeiam um número que ficou sozinho na linha."""
    for at in range(position, 0, -1):
        if NAMED_HEADING.match(_text(flow[at])):
            return False
        above = flow[at - 1]
        if LONE_LABEL.fullmatch(_text(above)):
            return True
        if above[0].kind not in ("title", "heading"):
            return False
    return False


def _text(group: list[_Element]) -> str:
    return " ".join(element.text for element in group)


def _breaks(group: list[_Element]) -> tuple[int, ...]:
    ends = accumulate(len(element.text) + 1 for element in group[:-1])
    return tuple(end - 1 for end in ends)


def _is_open(paragraph: list[_Element], following: _Element, margin: float) -> bool:
    """Diz se a frase de `paragraph` continua em `following`, que então só cita um artigo."""
    previous = paragraph[-1]
    if previous.kind != "text" or FINISHED.search(previous.text):
        return False
    if previous.text.split()[-1] in OPEN_WORDS:
        return True
    if ARTICLE.match(following.text) and not CITED.match(following.text):
        return bool(ANNOUNCES_NUMBER.search(previous.text)) and not _is_next_item(paragraph[0], following)
    if ANNOUNCES_NUMBER.search(previous.text):
        return True
    # A linha quebrou porque a palavra seguinte não cabia.
    full = previous.right + previous.size / 2 + following.first_word > margin
    return full or previous.text.endswith(",")


def _is_next_item(item: _Element, following: _Element) -> bool:
    """Um "2.2." logo depois do item "2.1." segue a lista, não é citação."""
    current, new = ARTICLE.match(item.text), ARTICLE.match(following.text)
    if not current or not new:
        return False
    prefix, number = re.findall(r"^(.*?)(\d+)\D*$", current["label"])[0]
    return bool(re.fullmatch(rf"{re.escape(prefix)}{int(number) + 1}\D*", new["label"]))


def _right_margin(pages: list[list[_Element]], width: float) -> float:
    """Mede até onde vão as linhas que quebram no meio de um parágrafo."""
    ends = [
        line.right
        for elements in pages
        for line, following in pairwise(elements)
        if _is_same_paragraph(line, following)
        and line.kind == "text"
        and not line.repeated
        and not FINISHED.search(line.text)
        and not _starts_item(following)
    ]
    return median(ends) if ends else width * UNMEASURED_LINE


def _closing_start(flow: list[list[_Element]], margin: float) -> int:
    """Acha o fecho: só nomes, datas e assinaturas dali até o fim do documento."""
    start = len(flow)
    for index in range(len(flow) - 1, -1, -1):
        text = ROLE.sub("#", _text(flow[index]))
        if flow[index][0].kind == "table" or _starts_item(flow[index][0]):
            break
        if CLOSING_START.fullmatch(text):
            start = index
        elif not CLOSING_REST.fullmatch(text):
            break
    if 0 < start < len(flow):
        paragraph = flow[start - 1]
        if paragraph[-1].text.endswith(":") or _is_open(paragraph, flow[start][0], margin):
            return len(flow)
    return start


def _body_size(pages: list[Any]) -> float:
    sizes = Counter(round(char["size"], 1) for page in pages for char in page.chars)
    return sizes.most_common(1)[0][0] if sizes else 0


def _split(page: Any) -> tuple[list[Any], list[dict[str, Any]]]:
    # Uma caixa em volta de um aviso também tem bordas, mas não é tabela.
    tables = [t for t in page.find_tables() if len(t.rows) > 1 and len(t.columns) > 1]
    cells = [cell for table in tables for cell in table.cells]

    def outside_tables(obj: dict[str, Any]) -> bool:
        if obj["object_type"] != "char":
            return True
        x = (obj["x0"] + obj["x1"]) / 2
        y = (obj["top"] + obj["bottom"]) / 2
        return not any(x0 <= x < x1 and top <= y < bottom for x0, top, x1, bottom in cells)

    return tables, page.filter(outside_tables).extract_text_lines(x_tolerance=X_TOLERANCE)


def _drop_footers(pages: list[Any], lines_by_page: list[list[dict[str, Any]]]) -> None:
    found: list[tuple[Any, list[dict[str, Any]], str]] = []
    for page, lines in zip(pages, lines_by_page, strict=True):
        if not lines or lines[-1]["top"] < page.height * FOOTER_ZONE:
            continue
        match = FOOTER.match(lines[-1]["text"])
        if match and int(match["number"]) == page.page_number:
            found.append((page, lines, match["name"]))

    names = Counter(name for _, _, name in found)
    for page, lines, name in found:
        # Numa página só nada se repete: o rodapé é reconhecido pela letra menor.
        if names[name] > 1 or (len(pages) == 1 and _is_small_print(page, lines[-1])):
            lines.pop()


def _is_small_print(page: Any, line: dict[str, Any]) -> bool:
    own = Counter(round(char["size"], 1) for char in line["chars"])
    others = Counter(round(char["size"], 1) for char in page.chars) - own
    return bool(others) and max(own) < others.most_common(1)[0][0]


def _mark_repeated(pages: list[list[_Element]], heights: list[float]) -> list[list[_Element]]:
    """Marca timbre e rodapé: linhas das pontas que se repetem em outra página, sem ser uma cópia dela."""
    printed = [{_place(element) for element in elements} for elements in pages]
    middle = [
        [element for element in elements if height * PAPER_EDGE <= element.top < height * (1 - PAPER_EDGE)]
        for elements, height in zip(pages, heights, strict=True)
    ]
    # O que só uma cópia da página repete: o artigo ou o título de seção na mesma altura.
    landmarks = [
        {_place(e) for e in elements if ARTICLE.match(e.text)}
        | {_place(e) for e in body if e.kind in ("title", "heading")}
        for elements, body in zip(pages, middle, strict=True)
    ]
    bodies = [{_place(element) for element in body} for body in middle]

    @cache
    def are_copies(one: int, other: int) -> bool:
        return (
            printed[one] == printed[other]
            or (bool(bodies[one]) and bodies[one] == bodies[other])
            or not landmarks[one].isdisjoint(landmarks[other])
        )

    marked: list[list[_Element]] = []
    for index, (elements, height) in enumerate(zip(pages, heights, strict=True)):

        def is_paper(element: _Element, page: int = index) -> bool:
            return not ARTICLE.match(element.text) and any(
                other != page and _place(element) in printed[other] and not are_copies(page, other)
                for other in range(len(pages))
            )

        first, last = 0, len(elements)
        while first < last and elements[first].top < height * PAPER_EDGE and is_paper(elements[first]):
            first += 1
        while (
            first < last
            and elements[last - 1].top >= height * (1 - PAPER_EDGE)
            and is_paper(elements[last - 1])
        ):
            last -= 1
        marked.append([replace(e, repeated=not first <= at < last) for at, e in enumerate(elements)])
    return marked


def _place(element: _Element) -> tuple[str, int]:
    """Texto e altura da linha, sem o número que muda de uma folha para outra."""
    text = element.text
    if not ARTICLE.match(text):
        unnumbered = re.sub(r"\d+", "#", text)
        # "Capítulo 1" e "Capítulo 2" são títulos diferentes, não a numeração da folha.
        if element.kind == "text" or PAGE_NUMBER.search(unnumbered):
            text = unnumbered
    return text, round(element.top)


def _elements(page: Any, tables: list[Any], lines: list[dict[str, Any]], body_size: float) -> list[_Element]:
    elements = [_line(line, body_size) for line in lines]
    for table in tables:
        cells = table.extract(x_tolerance=X_TOLERANCE)
        rows = tuple(tuple(" ".join((cell or "").split()) for cell in row) for row in cells)
        _, top, right, bottom = table.bbox
        doubts: tuple[Doubt, ...] = ()
        if any(None in row for row in cells):
            doubts += (Doubt.MERGED_CELLS,)
        if has_split_word(_bordered_cells(page, table), X_TOLERANCE):
            doubts += (Doubt.SPLIT_WORD,)
        elements.append(
            _Element(
                "table",
                _table_text(rows),
                top,
                bottom,
                body_size,
                rows,
                right,
                row_pages=(page.page_number,) * len(rows),
                source_text=_text_inside(page, table.bbox),
                doubts=doubts,
            )
        )
    return sorted(elements, key=lambda element: element.top)


def _text_inside(page: Any, box: tuple[float, float, float, float]) -> str:
    def is_inside(obj: dict[str, Any]) -> bool:
        return _is_inside(obj, box)

    return page.filter(is_inside).extract_text(x_tolerance=X_TOLERANCE)


def _is_inside(obj: dict[str, Any], box: tuple[float, float, float, float]) -> bool:
    x0, top, x1, bottom = box
    x, y = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
    return x0 <= x < x1 and top <= y < bottom


def _bordered_cells(page: Any, table: Any) -> list[BorderedCell]:
    chars = [char for char in page.chars if _is_inside(char, table.bbox)]
    cells: list[BorderedCell] = []
    for row in table.rows:
        _, top, _, bottom = row.bbox
        band = [char for char in chars if top <= (char["top"] + char["bottom"]) / 2 < bottom]
        cells += [
            (box[0], box[2], [char for char in band if _is_inside(char, box)]) for box in row.cells if box
        ]
    return cells


def _table_text(rows: tuple[tuple[str, ...], ...]) -> str:
    return "\n".join(" | ".join(row) for row in rows)


def _borderless_tables(
    pages: list[list[_Element]], sheets: list[Any]
) -> tuple[list[list[_Element]], list[RefusedTable]]:
    """Troca pelas tabelas sem bordas as linhas de texto que as formam."""
    places: list[tuple[int, int]] = []
    lines: list[Line | None] = []
    for page, (elements, sheet) in enumerate(zip(pages, sheets, strict=True)):
        raw = [(element.raw_line, element.repeated) for element in elements if element.raw_line]
        measured = iter(make_lines(sheet, raw, X_TOLERANCE))
        places += [(page, at) for at in range(len(elements))]
        lines += [next(measured) if element.raw_line else None for element in elements]
    result: list[list[_Element | None]] = [list(elements) for elements in pages]
    found, refused = find_tables(lines)
    for table in found:
        for index in table.lines:
            page, at = places[index]
            result[page][at] = None
        page, at = places[table.lines[0]]
        first = pages[page][at]
        bottom = max(pages[p][i].bottom for p, i in (places[index] for index in table.lines) if p == page)
        result[page][at] = _Element(
            "table",
            _table_text(table.rows),
            first.top,
            bottom,
            first.size,
            table.rows,
            row_pages=table.row_pages,
            source_text=table.source_text,
            doubts=table.doubts,
        )
    return [[element for element in elements if element] for elements in result], refused


def _join_tables(pages: list[list[_Element]], heights: list[float]) -> list[list[_Element]]:
    """Une a tabela com bordas que segue na outra página e marca as que só parecem seguir."""
    pages = [list(elements) for elements in pages]
    # Onde está a tabela que termina a página anterior e a altura em que ela termina.
    last: tuple[int, int, float] | None = None
    for number, elements in enumerate(pages):
        body = [at for at, element in enumerate(elements) if not element.repeated]
        joined = False
        if last and body and elements[body[0]].kind == "table":
            page, at, bottom = last
            table, following = pages[page][at], elements[body[0]]
            has_borders = bool(table.right and following.right)
            reaches_foot = bottom > heights[number - 1] / 2
            same_header = table.rows[0] == following.rows[0]
            unsure = (*table.doubts, *following.doubts)
            if same_header and has_borders and reaches_foot:
                if may_be_split(following.rows[1], table.rows[1:]):
                    unsure = (*unsure, Doubt.CONTINUATION)
                rows = table.rows + following.rows[1:]
                pages[page][at] = replace(
                    table,
                    text=_table_text(rows),
                    rows=rows,
                    row_pages=table.row_pages + following.row_pages[1:],
                    source_text=f"{table.source_text}\n{following.source_text}",
                    doubts=_unique(unsure),
                )
                elements.pop(body[0])
                joined = True
                last = (page, at, following.bottom)
            elif same_header or (not has_borders and unsure):
                pages[page][at] = _doubt_continuation(table)
                elements[body[0]] = _doubt_continuation(following)
            elif (
                has_borders
                and reaches_foot
                and len(table.rows[0]) == len(following.rows[0])
                and abs(table.right - following.right) <= 1
            ):
                elements[body[0]] = _doubt_continuation(following)
        remaining = [at for at, element in enumerate(elements) if not element.repeated]
        if remaining:
            end = elements[remaining[-1]]
            last = (number, remaining[-1], end.bottom) if end.kind == "table" else None
        elif not joined:
            last = None
    return pages


def _doubt_continuation(table: _Element) -> _Element:
    return replace(table, doubts=_unique((*table.doubts, Doubt.CONTINUATION)))


def _unique(doubts: tuple[Doubt, ...]) -> tuple[Doubt, ...]:
    return tuple(doubt for doubt in Doubt if doubt in doubts)


def _line(line: dict[str, Any], body_size: float) -> _Element:
    chars = [char for char in line["chars"] if not char["text"].isspace()]
    size = max(round(char["size"], 1) for char in chars)
    kind: BlockKind = "text"
    if size >= body_size * TITLE_SCALE:
        kind = "title"
    elif size >= body_size and all("Bold" in char["fontname"] for char in chars):
        kind = "heading"
    first_word = chars[len(line["text"].split()[0]) - 1]["x1"] - chars[0]["x0"]
    return _Element(
        kind, line["text"], line["top"], line["bottom"], size, (), line["x1"], first_word, raw_line=line
    )


def _group(elements: list[_Element], margin: float) -> list[list[_Element]]:
    groups: list[list[_Element]] = []
    for element in elements:
        if groups and _continues(groups[-1], element, margin):
            groups[-1].append(element)
        else:
            groups.append([element])
    return groups


def _continues(paragraph: list[_Element], element: _Element, margin: float) -> bool:
    return _is_same_paragraph(paragraph[-1], element) and (
        not _starts_item(element) or _is_open(paragraph, element, margin)
    )


def _starts_item(element: _Element) -> bool:
    return bool(ARTICLE.match(element.text) or ITEM_START.match(element.text))


def _is_same_paragraph(previous: _Element, element: _Element) -> bool:
    return (
        previous.kind == element.kind != "table"
        and previous.repeated == element.repeated
        and abs(previous.size - element.size) <= 0.5
        and element.top - previous.bottom <= PARAGRAPH_GAP * element.size
    )
