import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import IntEnum

from atrio_worker.ingestion.document import Block, Document, Doubt, RefusedTable, Skipped
from atrio_worker.ingestion.patterns import (
    ENUMERATOR,
    ITEM_START,
    LONE_LABEL,
    NAMED_HEADING,
    NAMED_LEVELS,
    WORD_NUMBER,
)

# Mudar a forma de dividir muda os códigos dos trechos.
CHUNKER_VERSION = 1

ENDS_SENTENCE = re.compile(r"[.!?][\"'\u201d\u2019)\]]*$")
STARTS_SENTENCE = re.compile(r"[\"'\u201c\u2018(\[]*[A-ZÀ-ÖØ-Þ§]")
# "Art.", "Sr.", "Ltda.": o ponto não encerra a frase.
ABBREVIATION = re.compile(r"\(?[A-ZÀ-ÖØ-Þ][a-zà-öø-ÿ]{0,3}\.")
# Um ponto antes disto, no começo do parágrafo, costuma ser de um rótulo ("II.", "PARÁGRAFO ÚNICO.").
SHORT_OPENING = 60
ITEM_NUMBER = re.compile(r"\s*Item\s+\d+")
ENDS_PARAGRAPH = re.compile(r"[.!?:;][\"'\u201d\u2019)\]]*$")


class _Cut(IntEnum):
    """Onde um trecho pode terminar, do melhor lugar para o pior."""

    PARAGRAPH = 0
    SENTENCE = 1
    # Entre um título e o seu texto, ou entre o cabeçalho e a primeira linha da tabela.
    GLUED = 2
    WORD = 3


@dataclass(frozen=True)
class DocumentSource:
    document_id: str
    building: str
    doc_type: str
    title: str


@dataclass(frozen=True)
class Part:
    text: str
    page: int
    # O que liga esta parte à anterior dentro do trecho.
    separator: str = ""
    # Título que já está no caminho da seção.
    in_section: bool = False
    # Cópia do cabeçalho da tabela; `page` é a folha onde ele foi lido.
    repeated_header: bool = False


@dataclass(frozen=True)
class Chunk:
    id: str
    document_id: str
    building: str
    doc_type: str
    document_title: str
    section: tuple[str, ...]
    article: str | None
    pages: tuple[int, ...]
    order: int
    parts: tuple[Part, ...]
    # Original, usado na citação.
    text: str
    # Com título e seção, usado na busca.
    search_text: str
    doubts: tuple[Doubt, ...] = ()
    table_sources: tuple[str, ...] = ()
    # Alguma linha precisou ser cortada ou ficou sem o cabeçalho.
    incomplete_table: bool = False


@dataclass(frozen=True)
class Split:
    chunks: tuple[Chunk, ...]
    skipped: tuple[Skipped, ...]
    refused_tables: tuple[RefusedTable, ...]


@dataclass(frozen=True)
class _Numbering:
    """Famílias em que a numeração de um título pode ser lida e, se for arábica, o número."""

    kinds: frozenset[str]
    number: tuple[int, ...] = ()


@dataclass
class _Heading:
    text: str
    # Posição na escada Parte > ... > Subseção; o assunto herda a do rótulo que ele nomeia.
    level: int | None
    article: str | None
    # Número do título ("1.", "Cláusula 1"), se houver.
    label: str | None
    numbering: _Numbering | None
    # Título sem rótulo nem nível que veio depois de um texto.
    opens_group: bool = False
    # Numeração que o título sem nível cobre, conhecida no primeiro texto abaixo dele.
    series: tuple[str | None] | None = None


@dataclass
class _Unit:
    """Um artigo ou uma seção sem numeração, com os títulos que o abrem."""

    section: tuple[str, ...]
    article: str | None
    blocks: list[Block] = field(default_factory=list[Block])
    has_body: bool = False


@dataclass(frozen=True)
class _Atom:
    """Palavra, ou pedaço de uma palavra maior que o limite."""

    text: str
    separator: str
    cut: _Cut
    page: int
    block: Block
    in_section: bool
    row: int = 0


def split_document(document: Document, source: DocumentSource, max_chars: int) -> Split:
    chunks: list[Chunk] = []
    for unit in _units(document.blocks):
        atoms = _atoms(unit, max_chars)
        for parts, blocks, incomplete in _pack(atoms, max_chars):
            chunks.append(_chunk(document, source, max_chars, unit, len(chunks), parts, blocks, incomplete))
    return Split(tuple(chunks), document.skipped, document.refused_tables)


def _is_head(block: Block) -> bool:
    if block.kind in ("title", "heading"):
        return True
    alone = LONE_LABEL.fullmatch(block.text)
    return bool(alone) and alone["label"] == block.article


def _units(blocks: Sequence[Block]) -> list[_Unit]:
    units: list[_Unit] = []
    unit: _Unit | None = None
    # Timbre e rodapé se repetem em várias folhas: cada texto entra uma vez, à parte.
    letterhead: dict[str, Block] = {}
    path: list[_Heading] = []
    # Os títulos ainda não encerrados por um irmão ou por um nível, mesmo os que já saíram do caminho.
    opened: list[_Heading] = []
    started = False
    read_text = False
    after_title = False
    for block in blocks:
        if not block.text.strip():
            continue
        if block.repeated:
            letterhead.setdefault(block.text, block)
            continue
        head = _is_head(block)
        # Um título numerado que não abre o que vem depois é um artigo inteiro em negrito.
        closed = unit is not None and not unit.has_body and not _belongs(block.article, unit.article)
        changed = unit is not None and unit.has_body and (head or block.article != unit.article)
        if unit is None or closed or changed:
            unit = _Unit((), block.article)
            units.append(unit)
        if head:
            # O título do documento, no começo, não é uma seção.
            if started or block.kind != "title" or NAMED_HEADING.match(block.text):
                # Numa unidade ainda sem texto, o bloco anterior é outro título.
                path = _open(
                    path,
                    opened,
                    block,
                    in_a_row=bool(unit.blocks),
                    after_title=after_title,
                    opens_document=not read_text,
                )
                started = True
            unit.article = block.article or unit.article
        else:
            path = [title for title in path if _covers(title, block.article)]
            unit.article = block.article
            unit.has_body = started = read_text = True
        after_title = head
        unit.section = tuple(title.text for title in path)
        unit.blocks.append(block)
    if letterhead:
        units.append(_Unit((), None, list(letterhead.values()), has_body=True))
    return units


def _open(
    path: list[_Heading],
    opened: list[_Heading],
    block: Block,
    in_a_row: bool,
    after_title: bool,
    opens_document: bool,
) -> list[_Heading]:
    """Caminho depois do título `block`: só ficam os que certamente o contêm.

    `in_a_row` diz que o título anterior ainda não tem texto e pode ser o de cima; `after_title`, que
    o bloco anterior é um título, mesmo que ele seja um artigo inteiro; `opens_document`, que ainda não
    houve texto.
    """
    named = NAMED_HEADING.match(block.text)
    numbered = None if named else ENUMERATOR.match(block.text) or ITEM_NUMBER.match(block.text)
    label = block.article or (numbered[0].strip() if numbered else None)
    numbering = None if named else _numbering(block.text, block.article)
    # O número sozinho na linha e o assunto abaixo dele são o mesmo artigo.
    subject_of = None if numbered or WORD_NUMBER.match(block.text) else block.article
    path = _close_siblings(path, opened, numbering, subject_of, block.article)
    level = None
    if named:
        level = NAMED_LEVELS.index(named[1].upper())
        # A numeração recomeça dentro de cada nível.
        opened[:] = [t for t in opened if t.level is not None and t.level < level]
        # Acima de um nível, um título solto só é certo antes de qualquer texto.
        kept = [
            t
            for t in path
            if (t.level < level if t.level is not None else opens_document and not t.numbering)
        ]
    elif in_a_row:
        kept = path
        if not label and path and _is_bare(path[-1].text):
            level = path[-1].level
        elif not numbering:
            # Sem número nem nível não se sabe qual contém qual: fica o mais próximo do texto.
            loose = next((i for i, t in enumerate(path) if t.level is None and not t.numbering), len(path))
            kept = path[:loose] + [t for t in path[loose:] if t.level is not None]
    else:
        # Depois de um texto, um título solto acabou: só passam os níveis e os números que contêm este.
        kept = [
            t
            for t in path
            if block.article and (t.level is not None or _contains(t.article or t.label, block.article))
        ]
    # O título que sobra de um grupo aberto depois de um texto ainda é desse grupo.
    opens_group = (
        level is None and label is None and (not after_title or (bool(opened) and opened[-1].opens_group))
    )
    opened.append(_Heading(block.text, level, block.article, label, numbering, opens_group))
    return [*kept, opened[-1]]


def _close_siblings(
    path: list[_Heading],
    opened: list[_Heading],
    new: _Numbering | None,
    subject_of: str | None,
    article: str | None,
) -> list[_Heading]:
    """Um irmão novo encerra o anterior e tudo o que veio depois dele."""
    siblings = [at for at, title in enumerate(opened) if new and _is_sibling(title, new, subject_of)]
    if not siblings:
        return path
    closed = opened[siblings[0] :]
    if article:
        # Os artigos são numerados através das seções: a que acabou de abrir não é do anterior.
        closed = [title for title in closed if not title.opens_group]
    # Entre letra e romano não há certeza: o anterior continua lembrado para o próximo irmão.
    certain = next((at for at in siblings if new and _same_kinds(opened[at], new)), None)
    if certain is not None:
        del opened[certain:]
    return [title for title in path if all(title is not other for other in closed)]


def _same_kinds(title: _Heading, new: _Numbering) -> bool:
    return title.numbering is not None and title.numbering.kinds == new.kinds


def _numbering(title: str, article: str | None) -> _Numbering | None:
    enumerator = ENUMERATOR.match(title)
    if not enumerator:
        worded = WORD_NUMBER.match(title) or WORD_NUMBER.match(article or "")
        if worded:
            word = worded["word"].casefold()
            # "Item 2" e "3." contam a mesma lista.
            kind = "número" if word == "item" else "art" if word == "artigo" else word
            return _Numbering(frozenset([kind]), _digits(worded["number"]))
        # O assunto de um número sozinho na linha ou o item "1.1" sem ponto.
        enumerator = ENUMERATOR.match(article or "")
    if not enumerator:
        return None
    number = enumerator["number"]
    if number[0].isdigit():
        return _Numbering(frozenset(["número"]), _digits(number))
    kinds: set[str] = set()
    if len(number) == 1:
        kinds.add("letra")
    # "c)" e "i)" podem ser letra ou romano: na dúvida, são irmãos dos dois.
    if set(number.casefold()) <= set("ivxlc"):
        kinds.add("romano")
    return _Numbering(frozenset(kinds))


def _digits(number: str) -> tuple[int, ...]:
    return tuple(int(part) for part in number.split(".")) if number[0].isdigit() else ()


def _is_sibling(title: _Heading, new: _Numbering, subject_of: str | None) -> bool:
    old = title.numbering
    if not old or not old.kinds & new.kinds or (subject_of and title.article == subject_of):
        return False
    # "2." fica acima de "2.1.".
    return not (
        old.number and len(new.number) > len(old.number) and new.number[: len(old.number)] == old.number
    )


def _is_bare(title: str) -> bool:
    """Diz se o título é só o nível e o número ("CAPÍTULO I"), sem o assunto na mesma linha."""
    named = NAMED_HEADING.match(title)
    return bool(named) and not title[named.end() :].strip(" .:-\u2013\u2014")


def _contains(number: str | None, article: str) -> bool:
    return number is not None and bool(re.search(r"\d", number)) and _belongs(article, number)


def _covers(title: _Heading, article: str | None) -> bool:
    """Diz se é certo que o título contém um texto com este número de artigo."""
    if title.level is not None:
        return True
    if title.article is not None:
        return _belongs(article, title.article)
    if title.series is None:
        # Uma seção numerada ("3. Recarga") pode ter uma introdução antes dos artigos.
        if article is None and title.label:
            return True
        title.series = (_series(article),)
    return title.series == (_series(article),)


def _series(label: str | None) -> str | None:
    """A numeração sem o último número: "Art. 5º" e "Art. 6º" são a mesma; "1.2" e "2.1", não."""
    return None if label is None else re.sub(r"[\d\sº°ª]+(?:-[A-Z])?\.?$", "", label).casefold()


def _belongs(article: str | None, heading: str | None) -> bool:
    """Diz se um título numerado pode abrir o artigo que vem depois: o mesmo ou um item dele."""
    if heading is None or article == heading:
        return True
    if article is None:
        return False
    outer, inner = re.findall(r"\d+", heading), re.findall(r"\d+", article)
    return len(inner) > len(outer) and inner[: len(outer)] == outer


def _atoms(unit: _Unit, max_chars: int) -> list[_Atom]:
    atoms: list[_Atom] = []
    previous: Block | None = None
    shortest = min(SHORT_OPENING, max_chars // 4)
    # Quanto do parágrafo já passou.
    read = 0
    for block in unit.blocks:
        in_section = _is_head(block) and block.text in unit.section
        whole_title = _is_head(block) and len(block.text) <= max_chars
        separator, cut = "\n", _Cut.PARAGRAPH
        if previous and _is_head(previous) and not previous.repeated:
            cut = _Cut.GLUED
        elif (
            previous
            and previous.kind == block.kind == "text"
            and previous.page != block.page
            and not ENDS_PARAGRAPH.search(previous.text)
            # Dois itens de lista seguidos ficam um em cada linha.
            and not (ITEM_START.match(previous.text) and ITEM_START.match(block.text))
        ):
            # A frase virou a folha.
            separator, cut = " ", _Cut.WORD
        if block.kind == "table" and block.rows:
            for row, (cells, page) in enumerate(zip(block.rows, block.row_pages, strict=True)):
                if row:
                    separator, cut = "\n", _Cut.GLUED if row == 1 else _Cut.PARAGRAPH
                for at, (_, word) in enumerate(_words(" | ".join(cells))):
                    place = (separator, cut) if at == 0 else (" ", _Cut.WORD)
                    atoms += _pieces(_Atom(word, *place, page, block, False, row), max_chars)
        else:
            before = ""
            if cut != _Cut.WORD:
                read = 0
            for at, (space, word) in enumerate(_words(block.text)):
                if at:
                    separator, cut = space, _Cut.WORD
                    if not whole_title and read >= shortest and _ends_sentence(before, word):
                        cut = _Cut.SENTENCE
                atoms += _pieces(_Atom(word, separator, cut, block.page, block, in_section), max_chars)
                before = word
                read += len(word) + 1
        previous = block
    return atoms


def _words(text: str) -> list[tuple[str, str]]:
    return re.findall(r"(\s*)(\S+)", text)


def _ends_sentence(word: str, following: str) -> bool:
    return bool(
        ENDS_SENTENCE.search(word) and not ABBREVIATION.fullmatch(word) and STARTS_SENTENCE.match(following)
    )


def _pieces(atom: _Atom, size: int) -> list[_Atom]:
    if len(atom.text) <= size:
        return [atom]
    return [
        _Atom(
            atom.text[start : start + size],
            "" if start else atom.separator,
            _Cut.WORD if start else atom.cut,
            atom.page,
            atom.block,
            atom.in_section,
            atom.row,
        )
        for start in range(0, len(atom.text), size)
    ]


def _length(atoms: Sequence[_Atom]) -> int:
    return sum(len(atom.separator) + len(atom.text) for atom in atoms) - len(atoms[0].separator)


def _pack(atoms: list[_Atom], max_chars: int) -> list[tuple[list[Part], list[Block], bool]]:
    result: list[tuple[list[Part], list[Block], bool]] = []
    start = 0
    while start < len(atoms):
        header, incomplete = _header_for(atoms, start, max_chars)
        length = (_length(header) + 1 if header else 0) - len(atoms[start].separator)
        end = start
        while end < len(atoms):
            length += len(atoms[end].separator) + len(atoms[end].text)
            if end > start and length > max_chars:
                break
            end += 1
        if end < len(atoms):
            end = _best_cut(atoms, start, end, max_chars)
            incomplete = incomplete or _is_inside_row(atoms, end)
        incomplete = incomplete or _is_inside_row(atoms, start)
        parts = _parts(header, atoms[start:end])
        result.append((parts, [atom.block for atom in (*header, *atoms[start:end])], incomplete))
        start = end
    return result


def _header_for(atoms: list[_Atom], start: int, max_chars: int) -> tuple[list[_Atom], bool]:
    """Cabeçalho a repetir num trecho que começa no meio de uma tabela, e se algo ficou de fora."""
    first = atoms[start]
    if not first.row:
        return [], False
    header = [atom for atom in atoms if atom.block is first.block and not atom.row]
    if not header:
        return [], False
    row = [first]
    for atom in atoms[start + 1 :]:
        if atom.block is not first.block or atom.row != first.row:
            break
        row.append(atom)
    room = max_chars - _length(header) - 1
    if _length(row) <= room:
        return header, False
    # A linha inteira cabe sem o cabeçalho: melhor do que cortá-la.
    if _length(row) <= max_chars and not _is_inside_row(atoms, start):
        return [], True
    # A linha é cortada de qualquer forma: o cabeçalho vai junto se ocupar até metade do limite.
    if room >= max_chars // 2 and len(first.text) <= room:
        return header, True
    return [], True


def _is_inside_row(atoms: list[_Atom], at: int) -> bool:
    atom = atoms[at]
    return (
        bool(at)
        and atom.block.kind == "table"
        and atoms[at - 1].block is atom.block
        and (atoms[at - 1].row == atom.row)
    )


def _best_cut(atoms: list[_Atom], start: int, end: int, max_chars: int) -> int:
    """Escolhe onde começa o próximo trecho, entre `start` (fora) e `end`."""
    places = range(end, start, -1)
    for wanted in (_Cut.PARAGRAPH, _Cut.SENTENCE):
        for at in places:
            if atoms[at].cut == wanted:
                return at
    for at in places:
        # Separar o título só vale se o que vem depois couber inteiro no trecho seguinte.
        if atoms[at].cut == _Cut.GLUED:
            following = at + 1
            while following < len(atoms) and atoms[following].cut > _Cut.GLUED:
                following += 1
            if _length(atoms[at:following]) <= max_chars:
                return at
    return end


def _parts(header: list[_Atom], atoms: list[_Atom]) -> list[Part]:
    """Junta as palavras seguidas que têm a mesma folha e o mesmo papel."""
    parts: list[Part] = []
    words = [(atom, True) for atom in header] + [(atom, False) for atom in atoms]
    for at, (atom, repeated) in enumerate(words):
        separator = atom.separator if at else ""
        if header and at == len(header):
            separator = "\n"
        last = parts[-1] if parts else None
        if (
            last
            and atom.block is words[at - 1][0].block
            and (last.page, last.in_section, last.repeated_header) == (atom.page, atom.in_section, repeated)
        ):
            parts[-1] = Part(
                last.text + separator + atom.text,
                last.page,
                last.separator,
                last.in_section,
                repeated,
            )
        else:
            parts.append(Part(atom.text, atom.page, separator, atom.in_section, repeated))
    return parts


def _chunk(
    document: Document,
    source: DocumentSource,
    max_chars: int,
    unit: _Unit,
    order: int,
    parts: list[Part],
    blocks: list[Block],
    incomplete: bool,
) -> Chunk:
    text = "".join(part.separator + part.text for part in parts)
    body = "".join(part.separator + part.text for part in parts if not part.in_section).strip()
    key = [
        CHUNKER_VERSION,
        max_chars,
        source.document_id,
        source.building,
        document.content_hash,
        order,
        text,
    ]
    doubts = {doubt for block in blocks for doubt in block.doubts}
    return Chunk(
        id=hashlib.sha256(json.dumps(key).encode()).hexdigest(),
        document_id=source.document_id,
        building=source.building,
        doc_type=source.doc_type,
        document_title=source.title,
        section=unit.section,
        article=unit.article,
        pages=tuple(sorted({part.page for part in parts if not part.repeated_header})),
        order=order,
        parts=tuple(parts),
        text=text,
        search_text="\n".join(item for item in (source.title, *unit.section, body) if item),
        doubts=tuple(doubt for doubt in Doubt if doubt in doubts),
        table_sources=tuple(dict.fromkeys(block.source_text for block in blocks if block.source_text)),
        incomplete_table=incomplete,
    )
