"""Mascara o documento lido, inclusive o dado partido entre linhas, células, blocos ou páginas."""

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, fields, is_dataclass, replace
from datetime import date
from enum import Enum, auto
from itertools import pairwise
from typing import Any

from atrio_worker.ingestion.document import Block, Document, Page
from atrio_worker.privacy import MARKERS, Span, blank, find_personal_data, mask_personal_data

EMAIL = MARKERS["email"]
PHONE = MARKERS["mobile"]
# Com DDD ou +55, um telefone tem ao menos isto.
FEWEST_DIGITS_WITH_AREA_CODE = 10
# Nenhum dado partido é maior do que isto de cada lado da quebra.
EMAIL_WINDOW = 300
NUMBER_WINDOW = 40
FEWEST_DIGITS = 8
MAX_BREAKS = 3
SEPARATORS = "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212./@+"
# Uma tabela de números não tem isto; um CPF ou telefone escrito por extenso, sim.
PERSONAL_FORMAT = re.compile(rf"[(+{re.escape(SEPARATORS[:8])}]")
NUMERIC = frozenset(f"0123456789(){SEPARATORS}")
# "1.", "2.1.", "3)": o começo de um item, não o resto do número da linha de cima.
ITEM_NUMBER = re.compile(r"\d{1,2}(?:\.\d{1,2})*[.)]?")
# Um código de conteúdo pode ter 11 algarismos seguidos por acaso.
HASH = re.compile(r"[0-9a-f]{64}")
AREA_CODE = re.compile(r"\W*\d{1,3}\W*")
# O resto do endereço ficou longe, em outra coluna: o começo já identifica a pessoa.
CUT_EMAIL = re.compile(r"(?<![^\s(<:;,\"'])(?=[^\s@]*[^\W\d_])[\w.+'-]{1,64}@(?!\S)")


class _Join(Enum):
    """O que os textos juntados são um do outro."""

    LINES = auto()
    CELL_WORDS = auto()
    ROW = auto()
    # Células de linhas vizinhas, ou uma célula e o texto ao lado: só o que está visivelmente partido.
    NEIGHBOURS = auto()


@dataclass(frozen=True)
class MaskedDocument:
    document: Document
    counts: Counter[str]


def mask_document(document: Document) -> MaskedDocument:
    masked, counts = document, Counter[str]()
    # O celular sem DDD fica por último: o DDD pode estar na célula ao lado.
    for allow_bare in (False, True):
        # Tirar um pedaço de dado deixa vizinhas células que estavam separadas.
        while True:
            masked, found = _mask_once(masked, allow_bare)
            if not found:
                break
            counts += found
    return MaskedDocument(mask_fields(_without_cut_labels(document, masked)), counts)


def mask_fields[T](value: T) -> T:
    """Mascara todo texto guardado, em qualquer campo. É também a conferência final: não pode mudar nada.

    Lê linha por linha: o que as quebras partem já foi decidido por `mask_document`.
    """
    masked: Any = value
    if type(value) is str:
        if not HASH.fullmatch(value):
            masked = "\n".join(mask_personal_data(line) for line in value.split("\n"))
    elif isinstance(value, tuple):
        masked = tuple(mask_fields(item) for item in value)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    elif is_dataclass(value) and not isinstance(value, type):
        masked = replace(value, **{f.name: mask_fields(getattr(value, f.name)) for f in fields(value)})
    elif value is not None and not isinstance(value, int | date | Enum | Counter):
        raise TypeError("This field type has no masking rule")
    return masked


def _without_cut_labels(original: Document, masked: Document) -> Document:
    """O número do artigo lido de dentro de um CPF ou telefone não é um artigo."""
    cut = {
        before.article
        for before, after in zip(original.blocks, masked.blocks, strict=True)
        if before.article
        and before.text.startswith(before.article)
        and not after.text.startswith(before.article)
    }
    blocks = tuple(replace(b, article=None) if b.article in cut else b for b in masked.blocks)
    return replace(masked, blocks=blocks)


def _mask_once(document: Document, allow_bare: bool) -> tuple[Document, Counter[str]]:
    texts = [block.text for block in document.blocks]
    rows = [[list(row) for row in block.rows] for block in document.blocks]
    counts: Counter[str] = Counter()

    body = [at for at, block in enumerate(document.blocks) if not block.repeated]
    for run in _runs(document.blocks, body):
        counts += _mask_lines(document.blocks, texts, run, allow_bare)

    # Timbre e rodapé: o mesmo dado repetido em várias folhas conta uma vez.
    seen: set[tuple[str, ...]] = set()
    for page in document.pages:
        paper = [
            at for at, b in enumerate(document.blocks) if b.repeated and not b.rows and b.page == page.number
        ]
        original = tuple(texts[at] for at in paper)
        found = _mask_lines(document.blocks, texts, paper, allow_bare)
        if original not in seen:
            counts += found
        seen.add(original)

    tables = [at for at in body if document.blocks[at].rows]
    found_in = {at: _mask_cells(rows[at], allow_bare) for at in tables}
    broken: set[int] = set()
    for group in _table_groups(document.blocks, body):
        header = document.blocks[group[0]].rows[0]
        for column in range(len(header)):
            cells = [
                (at, row)
                for at in group
                for row, original in enumerate(document.blocks[at].rows)
                if (at == group[0] or original != header) and rows[at][row][column]
            ]
            column_texts = [rows[at][row][column] for at, row in cells]
            masked, found = _mask_together(column_texts, _Join.NEIGHBOURS, allow_bare)
            for (at, row), text in zip(cells, masked, strict=True):
                if text != rows[at][row][column]:
                    rows[at][row][column] = text
                    broken.add(at)
            counts += found
    for above, below in pairwise(body):
        if bool(rows[above]) != bool(rows[below]):
            table, edge = (above, -1) if rows[above] else (below, 0)
            for column, cell in enumerate(rows[table][edge]):
                pair = [cell, texts[below]] if table == above else [texts[above], cell]
                masked, found = _mask_together(pair, _Join.NEIGHBOURS, allow_bare)
                if found:
                    rows[table][edge][column] = masked[0 if table == above else 1]
                    texts[below if table == above else above] = masked[1 if table == above else 0]
                    broken.add(table)
                    counts += found

    blocks = list(document.blocks)
    for at, block in enumerate(blocks):
        if not block.rows:
            (source,), _ = _mask_together([block.source_text], _Join.LINES, allow_bare)
            blocks[at] = replace(block, text=texts[at], source_text=source, breaks=())
            continue
        found, crossed = found_in.get(at) or _mask_cells(rows[at], allow_bare)
        counts += found
        text = "\n".join(" | ".join(row) for row in rows[at])
        (source,), in_source = _mask_together([block.source_text], _Join.LINES, allow_bare)
        # No texto corrido, as linhas de uma célula ficam entre as das outras colunas: um dado
        # partido só é visto nas células.
        if crossed or at in broken or in_source != found:
            source = text
        blocks[at] = replace(
            block, text=text, rows=tuple(tuple(row) for row in rows[at]), source_text=source, breaks=()
        )

    # Refeito a partir dos blocos: um dado partido entre folhas não aparece na folha sozinha.
    pages = tuple(Page(page.number, _page_text(blocks, page.number)) for page in document.pages)
    return replace(document, pages=pages, blocks=tuple(blocks)), counts


def _runs(blocks: Sequence[Block], body: Sequence[int]) -> list[list[int]]:
    """Blocos de texto seguidos, sem tabela entre eles."""
    runs: list[list[int]] = [[]]
    for at in body:
        if blocks[at].rows:
            runs.append([])
        else:
            runs[-1].append(at)
    return [run for run in runs if run]


def _table_groups(blocks: Sequence[Block], body: Sequence[int]) -> list[list[int]]:
    """Tabelas seguidas com as mesmas colunas: a segunda pode continuar a primeira."""
    groups: list[list[int]] = []
    previous: Block | None = None
    for at in body:
        block = blocks[at]
        if block.rows:
            if previous and previous.rows and len(previous.rows[0]) == len(block.rows[0]):
                groups[-1].append(at)
            else:
                groups.append([at])
        previous = block
    return groups


def _mask_lines(
    blocks: Sequence[Block], texts: list[str], run: Sequence[int], allow_bare: bool
) -> Counter[str]:
    lines: list[str] = []
    for at in run:
        chars = list(texts[at])
        for place in blocks[at].breaks:
            chars[place] = "\n"
        lines.append("".join(chars))
    masked, counts = _mask_together(lines, _Join.LINES, allow_bare)
    for at, text in zip(run, masked, strict=True):
        texts[at] = text.replace("\n", " ") if blocks[at].breaks else text
    return counts


def _mask_cells(rows: list[list[str]], allow_bare: bool) -> tuple[Counter[str], bool]:
    counts: Counter[str] = Counter()
    crossed = False
    for row in rows:
        for column, cell in enumerate(row):
            (row[column],), found = _mask_together([cell], _Join.CELL_WORDS, allow_bare)
            counts += found
        filled = [column for column, cell in enumerate(row) if cell]
        masked, found = _mask_together([row[column] for column in filled], _Join.ROW, allow_bare)
        for column, cell in zip(filled, masked, strict=True):
            row[column] = cell
        counts += found
        crossed = crossed or bool(found)
    return counts, crossed


def _mask_together(texts: Sequence[str], join: _Join, allow_bare: bool) -> tuple[list[str], Counter[str]]:
    joined = "\n".join(texts)
    spaced = re.sub(r"\s", " ", joined)
    breaks = [m.start() for m in re.finditer(r"\s" if join is _Join.CELL_WORDS else r"\n", joined)]
    spans = [
        span
        for span in find_personal_data(spaced)
        if (allow_bare or not _is_bare_mobile(spaced, span))
        and (join in (_Join.LINES, _Join.CELL_WORDS) or _is_broken_by_cells(spaced, span, breaks, join))
    ]
    hidden = blank(spaced, spans)
    for width in range(1, MAX_BREAKS + 1):
        for at in range(len(breaks) - width + 1):
            span = _find_glued(hidden, breaks[at : at + width], join, allow_bare)
            if span:
                spans.append(span)
                hidden = blank(hidden, [span])
    if join in (_Join.LINES, _Join.CELL_WORDS):
        spans += [(*match.span(), EMAIL) for match in CUT_EMAIL.finditer(hidden)]
    return _replace(texts, sorted(spans), join), Counter(marker for _, _, marker in spans)


def _is_bare_mobile(text: str, span: Span) -> bool:
    start, end, marker = span
    return marker == PHONE and sum(map(str.isdecimal, text[start:end])) < FEWEST_DIGITS_WITH_AREA_CODE


def _is_broken_by_cells(text: str, span: Span, breaks: Sequence[int], join: _Join) -> bool:
    start, end, _ = span
    crossed = breaks[bisect_right(breaks, start) : bisect_left(breaks, end - 1)]
    if not crossed:
        return False
    if _is_bare_mobile(text, span):
        # "95000", "-" e "1200", ou "95000" e "-1200", são valores vizinhos.
        return len(crossed) == 1 and text[crossed[0] - 1] in SEPARATORS[:8]
    has_format = bool(PERSONAL_FORMAT.search(text[start:end]))
    if join is _Join.ROW:
        # Três colunas só com números inteiros são uma tabela de valores, não um telefone.
        return len(crossed) == 1 or has_format
    # "20" acima de "3000-4000" não é DDD.
    above = text[start : crossed[0]]
    return all(_is_cut(text, at) for at in crossed) or (has_format and not above.isdecimal())


def _is_cut(text: str, at: int) -> bool:
    """Diz se um dos lados da quebra não termina ou não começa ali: "98888-", "(11)", "@example"."""
    return text[at - 1] in f"{SEPARATORS}()" or text[at + 1 : at + 2] in tuple(SEPARATORS)


def _find_glued(text: str, breaks: Sequence[int], join: _Join, allow_bare: bool) -> Span | None:
    """Procura um dado que só aparece quando as quebras de linha somem."""
    first, last = breaks[0], breaks[-1]
    if text[first - 1 : first].isspace() or text[last + 1 : last + 2].isspace():
        return None
    middle = [text[one + 1 : other] for one, other in pairwise(breaks)]
    if any(not part or " " in part for part in middle):
        return None
    before, after = text[max(0, first - EMAIL_WINDOW) : first], text[last + 1 : last + EMAIL_WINDOW]
    left, right = before.rpartition(" ")[2], after.partition(" ")[0]
    if not left or not right:
        return None
    needs_format = False
    if "@" not in left + "".join(middle) + right:
        before, after = before[-NUMBER_WINDOW:], after[:NUMBER_WINDOW]
        edges = [left[-1], right[0], *(char for part in middle for char in (part[0], part[-1]))]
        nearby = before + "".join(middle) + after
        if not NUMERIC.issuperset(edges) or sum(map(str.isdecimal, nearby)) < FEWEST_DIGITS:
            return None
        needs_format = not all(_is_cut(text, at) for at in breaks) and (
            join in (_Join.ROW, _Join.NEIGHBOURS)
            or (join is _Join.LINES and bool(ITEM_NUMBER.fullmatch(right)))
        )
        if needs_format and not PERSONAL_FORMAT.search(nearby):
            return None
    low = first - len(before)
    glued = before + "".join(middle) + after
    for start, end, marker in find_personal_data(glued):
        if _is_bare_mobile(glued, (start, end, marker)):
            # "90010-150" e "3", ou "9" e "2025-2026", são dois números, a não ser sozinhos na célula.
            fills_cell = join is _Join.CELL_WORDS and end - start + len(breaks) == len(text)
            if not (allow_bare and fills_cell):
                continue
        crosses = start < len(before) and end > len(before) + sum(map(len, middle))
        if crosses and (not needs_format or PERSONAL_FORMAT.search(glued[start:end])):
            return low + start, low + end + len(breaks), marker
    return None


def _replace(texts: Sequence[str], spans: Sequence[Span], join: _Join) -> list[str]:
    result = list(texts)
    offsets = [0]
    for text in texts:
        offsets.append(offsets[-1] + len(text) + 1)
    for start, end, marker in reversed(spans):
        touched = range(bisect_right(offsets, start) - 1, bisect_left(offsets, end))
        pieces = [
            (at, max(start - offsets[at], 0), min(end - offsets[at], len(texts[at])))
            for at in touched
            if start < offsets[at] + len(texts[at])
        ]
        largest = max(pieces, key=lambda piece: piece[2] - piece[1])
        for at, low, high in pieces:
            is_area_code = join is _Join.ROW and marker != EMAIL and AREA_CODE.fullmatch(texts[at][low:high])
            if at != largest[0] and is_area_code:
                # Pode ser o DDD ou o número da unidade; sozinho, não identifica ninguém.
                continue
            kept = result[at][:low] + (marker if at == largest[0] else "") + result[at][high:]
            result[at] = kept if at == largest[0] else kept.strip()
    return result


def _page_text(blocks: Sequence[Block], number: int) -> str:
    lines: list[str] = []
    for block in blocks:
        if block.rows:
            pairs = zip(block.rows, block.row_pages, strict=True)
            lines += [" | ".join(row) for row, page in pairs if page == number]
        elif block.page == number and block.text:
            lines.append(block.text)
    return "\n".join(lines)
