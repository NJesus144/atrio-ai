"""Acha tabelas sem bordas pela posição das palavras.

Colunas são faixas verticais que nenhuma palavra cruza, com o conteúdo de cada lado alinhado.
Linhas são separadas por um espaço maior que o de dentro da célula. Em ordem de força, decidem:
o espaço vertical de dois tamanhos, que prova as linhas; o cabeçalho com letra própria, que prova
a tabela; e só então o conteúdo. Sinais que se contradizem geram dúvida. O trecho com colunas que
fica como texto é devolvido com o motivo (`NotTable`).
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from itertools import pairwise
from operator import itemgetter
from statistics import median
from typing import Any

from pdfplumber.utils.clustering import cluster_objects
from pdfplumber.utils.text import extract_words

from atrio_worker.ingestion.document import Doubt, NotTable, RefusedTable

# A mesma folga vertical com que o leitor junta as palavras de uma linha.
LINE_TOLERANCE = 3
# A maior margem interna de cada lado numa tabela comum (Word usa 5,4 pt; reportlab e LaTeX, 6).
CELL_MARGIN = 6.0
# Até onde o alinhamento do texto pode mostrar uma margem maior que essa.
WIDEST_CELL_MARGIN = 14.0
# Vão entre letras de uma palavra, em múltiplos do tamanho: acima disso, são colunas coladas.
LETTER_GAP = 0.04
# Diferença de posição, em pontos, que ainda é a mesma posição.
SAME_PLACE = 1.0
# Diferença de tamanho de letra que ainda é a mesma letra.
SAME_SIZE = 0.5
# Em múltiplos do espaço da própria letra.
WIDE_GAP = 1.5
SAME_SPACE = 0.2
# Espaço vertical, em múltiplos do tamanho da letra, até onde duas linhas são o mesmo parágrafo.
PARAGRAPH_GAP = 0.8
USUAL_SPACE = 0.28
# Quantas palavras tem, no mínimo, a linha comum de um texto corrido.
PHRASE_WORDS = 3
# Até quantas linhas de texto o cabeçalho quebrado ocupa.
HEADER_LINES = 3
# Quantas linhas olhar para achar o cabeçalho repetido no alto da página.
LINES_PER_PAGE = 60

# Linha para assinar.
SIGNING_LINE = re.compile(r"[_\s]+")
# Pontilhado que liga um título ao número da página, no fim da linha.
LEADER = re.compile(r"\w.*(?:[.\u2026]\s?){4,}\s*(\d{1,3})[.\s]*")
MARKER = re.compile(
    # Um marcador fora da letra do arquivo chega como "(cid:127)".
    r"(?:(?:\(cid:\d+\))+|[\u2013\u2014\u2022\u25cf\u25aa·*-]|\(?(?:\d{1,3}|[a-zA-Z]|[ivxIVX]+)[.)]|\d+(?:\.\d+)+\.?)(?=\s|$)"
)
FULL_NAME = re.compile(r"[A-ZÀ-Ú][\w.'-]*(?: (?:(?:d[aeo]s?|e|DE|D[AO]S?) )?[A-ZÀ-Ú][\w.'-]*)+")
# Palavras de colunas que se encostam: "70Portaria", "limpoBloco", "ha18".
JOINED_WORDS = re.compile(r"[a-zà-ú][A-ZÀ-Ú]|\d[A-ZÀ-Ú][a-zà-ú]|[a-zà-ú]{2}\d")
# Uma assinatura tem, embaixo do nome, no máximo cargo, unidade e documento.
SIGNATURE_ROWS = 3
# Um número inteiro não quebra de uma linha para outra.
NUMBER = re.compile(r"(?:R\$ ?)?-?\d[\d.,]*%?")


Interval = tuple[float, float]
# Texto, começo, fim e largura da primeira letra.
Word = tuple[str, float, float, float]
# Uma célula com bordas: as bordas da esquerda e da direita e as letras de dentro.
BorderedCell = tuple[float, float, list[dict[str, Any]]]


@dataclass(frozen=True)
class Line:
    page: int
    top: float
    bottom: float
    size: float
    text: str
    words: tuple[Word, ...]
    space: float
    style: tuple[str, float, str]
    in_lower_half: bool
    # Timbre ou rodapé.
    repeated: bool
    # Alguma palavra pode ser a junção de duas colunas coladas.
    has_joined_words: bool


@dataclass(frozen=True)
class FoundTable:
    rows: tuple[tuple[str, ...], ...]
    row_pages: tuple[int, ...]
    source_text: str
    doubts: tuple[Doubt, ...]
    # Posições, na sequência recebida, das linhas que formam a tabela.
    lines: tuple[int, ...]


@dataclass(frozen=True)
class _Cell:
    text: str
    x0: float
    x1: float
    first_word: float
    last_word: float
    # Largura da primeira letra ou, se maior, a média das letras da primeira palavra.
    letter: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0


@dataclass(frozen=True)
class _Entry:
    index: int
    line: Line
    # Primeira linha da tabela depois de uma virada de página.
    after_break: bool = False


def make_lines(page: Any, raw_lines: Sequence[tuple[dict[str, Any], bool]], x_tolerance: float) -> list[Line]:
    """Mede as linhas de uma página; cada uma vem com o aviso de que é timbre ou rodapé."""
    spaces: dict[tuple[str, float], list[float]] = {}
    for char in page.chars:
        if char["text"] == " ":
            spaces.setdefault((char["fontname"], round(char["size"], 1)), []).append(char["x1"] - char["x0"])
    widths = {font: median(values) for font, values in spaces.items()}
    return [_measure(raw, repeated, page, widths, x_tolerance) for raw, repeated in raw_lines]


def _measure(
    raw: dict[str, Any],
    repeated: bool,
    page: Any,
    spaces: dict[tuple[str, float], float],
    x_tolerance: float,
) -> Line:
    chars = [char for char in raw["chars"] if not char["text"].isspace()]
    size = max(char["size"] for char in chars)
    styles = Counter(
        (char["fontname"], round(char["size"], 1), str(char["non_stroking_color"])) for char in chars
    )
    style = styles.most_common(1)[0][0]
    fontname, letter, _ = style
    # Há arquivos sem o caractere de espaço; na letra de largura fixa ele mede o mesmo que os outros.
    each = [char["x1"] - char["x0"] for char in chars]
    usual: float = max(each) if len(each) > 2 and max(each) - min(each) < 0.01 else size * USUAL_SPACE
    found = extract_words(chars, x_tolerance=x_tolerance, return_chars=True)
    return Line(
        page.page_number,
        raw["top"],
        raw["bottom"],
        size,
        raw["text"],
        tuple(sorted(map(_word, found), key=lambda word: word[1])),
        spaces.get((fontname, letter), usual),
        style,
        raw["bottom"] > page.height / 2,
        repeated,
        any(_is_joined(word["chars"], size) for word in found),
    )


def _word(found: dict[str, Any]) -> Word:
    first = found["chars"][0]
    return found["text"], found["x0"], found["x1"], first["x1"] - first["x0"]


def _is_joined(chars: list[dict[str, Any]], size: float) -> bool:
    gaps = [after["x0"] - before["x1"] for before, after in pairwise(chars)]
    return len(gaps) > 1 and max(gaps) - median(gaps) > LETTER_GAP * size


def find_tables(lines: Sequence[Line | None]) -> tuple[list[FoundTable], list[RefusedTable]]:
    """Recebe as linhas do documento em ordem; None é algo que interrompe uma tabela."""
    found: list[FoundTable] = []
    # O começo e o fim do trecho recusado, para não repetir o aviso nem avisar do que virou tabela.
    refused: list[tuple[int, int, RefusedTable]] = []
    index = free = rejected_until = 0
    while index < len(lines):
        line = lines[index]
        previous = lines[index - 1] if index else None
        changes_style = line is not None and (previous is None or previous.style != line.style)
        if line and _wide_gaps(line) and (index >= rejected_until or changes_style):
            region = _grow(lines, index)
            if index > free and previous and region.is_headed_by(previous, line):
                region = _grow(lines, index - 1)
            table = _read(lines, region)
            if isinstance(table, NotTable):
                start, end = region.entries[0].index, region.entries[-1].index
                if not _is_labeled(region) and not (refused and start <= refused[-1][1]):
                    refused.append((start, end, RefusedTable(region.entries[0].line.page, table)))
                if table is not NotTable.NO_HEADER:
                    index = free = end + 1
                    continue
                # Uma linha com outra letra, mais abaixo, ainda pode ser o cabeçalho.
                rejected_until = end + 1
            elif table:
                found.append(table)
                index = free = table.lines[-1] + 1
                continue
            # Um trecho longo já recusado não é tentado de novo a cada linha.
            if len(region.entries) > 4:
                rejected_until = region.entries[-1].index + 1
        index += 1
    read = {at for table in found for at in table.lines}
    return found, [reason for start, end, reason in refused if read.isdisjoint(range(start, end + 1))]


def has_split_word(cells: Sequence[BorderedCell], x_tolerance: float) -> bool:
    """Diz se alguma célula de uma tabela com bordas pode ter uma palavra cortada entre duas linhas."""
    for x0, x1, chars in cells:
        lines = _cell_lines(chars, x_tolerance)
        width = x1 - x0 - 2 * _margin(lines, x0, x1)
        if any(_may_be_one_word(above, below, width) for above, below in pairwise(lines)):
            return True
    return False


def _margin(lines: Sequence[_Cell], x0: float, x1: float) -> float:
    """A margem de cada lado: a comum, ou a maior que o alinhamento das próprias linhas mostra."""
    if not lines:
        return CELL_MARGIN
    starts_together = max(line.x0 for line in lines) - min(line.x0 for line in lines) <= SAME_PLACE
    ends_together = max(line.x1 for line in lines) - min(line.x1 for line in lines) <= SAME_PLACE
    # Linhas da mesma largura coincidem dos dois lados até no centro: não mostram o alinhamento.
    if starts_together == ends_together:
        return CELL_MARGIN
    distance = min(line.x0 for line in lines) - x0 if starts_together else x1 - max(line.x1 for line in lines)
    # O texto só aumenta a margem: o que chega perto da borda ou passa dela não a diminui.
    return max(CELL_MARGIN, min(distance, WIDEST_CELL_MARGIN))


def _cell_lines(chars: list[dict[str, Any]], x_tolerance: float) -> list[_Cell]:
    words = extract_words(chars, x_tolerance=x_tolerance, return_chars=True)
    lines = cluster_objects(words, itemgetter("doctop"), LINE_TOLERANCE)
    return [
        cell
        for line in lines
        if (cell := _cell([_word(word) for word in sorted(line, key=itemgetter("x0"))]))
    ]


def may_be_split(row: Sequence[str], others: Sequence[Sequence[str]]) -> bool:
    """Diz se a primeira linha de uma página pode ser o resto de uma linha da página anterior."""

    def usually_lower(column: int) -> bool:
        return sum(other[column][:1].islower() for other in others) * 2 > len(others)

    return not row[0] or any(cell[:1].islower() and not usually_lower(at) for at, cell in enumerate(row))


def _gaps(words: Sequence[Word]) -> list[Interval]:
    return [(before[2], after[1]) for before, after in pairwise(words)]


def _wide_gaps(line: Line, words: Sequence[Word] | None = None) -> list[Interval]:
    gaps = _gaps(words or line.words)
    widths = [end - start for start, end in gaps]
    if _is_even(line, gaps) and max(widths) < line.size:
        return []
    return [gap for gap, width in zip(gaps, widths, strict=True) if width > line.space * WIDE_GAP]


def _is_even(line: Line, gaps: list[Interval]) -> bool:
    """O texto justificado abre todos os espaços por igual."""
    widths = [end - start for start, end in gaps]
    return len(widths) > 1 and max(widths) - min(widths) < line.space / 2


def _inside(inner: Interval, outer: Interval) -> bool:
    return outer[0] - 0.01 <= inner[0] and inner[1] <= outer[1] + 0.01


@dataclass
class _Region:
    entries: list[_Entry] = field(default_factory=list[_Entry])
    repeated_header: list[int] = field(default_factory=list[int])
    doubts: set[Doubt] = field(default_factory=set[Doubt])
    covered: list[Interval] = field(default_factory=list[Interval])
    # Faixas livres, e quais delas têm prova de separar duas colunas.
    corridors: list[Interval] = field(default_factory=list[Interval])
    proven: list[bool] = field(default_factory=list[bool])
    # Por coluna, o menor e o maior valor de início, meio e fim: um deles tem de coincidir.
    edges: list[list[Interval]] = field(default_factory=list[list[Interval]])
    # Quantas linhas do começo têm a letra do cabeçalho; sem letra própria, uma.
    header_lines: int = 1
    has_styled_header: bool = False

    @property
    def bounds(self) -> list[Interval]:
        return [corridor for corridor, proven in zip(self.corridors, self.proven, strict=True) if proven]

    def add(self, entry: _Entry) -> bool:
        """Inclui a linha, se ela respeitar as colunas já provadas."""
        line = entry.line
        if SIGNING_LINE.fullmatch(line.text):
            return False
        covered = _merge([*self.covered, *((x0, x1) for _, x0, x1, _ in line.words)])
        corridors = [(before[1], after[0]) for before, after in pairwise(covered)]
        old_bounds = self.bounds
        ends_header = self._ends_header(line)
        self.entries.append(entry)
        saved = (self.covered, self.corridors, self.proven, self.edges)
        if ends_header:
            self.header_lines, self.has_styled_header = len(self.entries) - 1, True
        self.covered = covered
        same_shape = (
            len(corridors) == len(self.corridors)
            and all(map(_inside, corridors, self.corridors))
            and not ends_header
            and len(self.entries) > 2
        )
        self.corridors = corridors
        if same_shape:
            self.proven = [old or new for old, new in zip(self.proven, _proofs(line, corridors), strict=True)]
        else:
            proofs = [_proofs(each.line, corridors) for each in self.entries]
            self.proven = [any(proof) for proof in zip(*proofs, strict=True)]
        for old in old_bounds:
            self._inherit(old)
        if same_shape and len(self.bounds) == len(old_bounds):
            self.edges = _widen(self.edges, self.cells(line))
        else:
            self.edges = [[] for _ in range(len(self.bounds) + 1)]
            for each in self.entries[self.header_lines :]:
                self.edges = _widen(self.edges, self.cells(each.line))
        kept = all(any(_inside(new, old) for new in self.bounds) for old in old_bounds)
        if kept and all(not column or _is_aligned(column) for column in self.edges):
            return True
        self.entries.pop()
        self.covered, self.corridors, self.proven, self.edges = saved
        if ends_header:
            self.header_lines, self.has_styled_header = 1, False
        return False

    def _ends_header(self, line: Line) -> bool:
        """Diz se a letra muda aqui porque o cabeçalho acabou, e não por ser uma linha de total."""
        above = [entry.line for entry in self.entries[: HEADER_LINES + 1]]
        if not above or self.has_styled_header or line.style == above[0].style or len(above) > HEADER_LINES:
            return False
        inner = [after.top - before.bottom for before, after in pairwise(above)]
        return not inner or max(inner) + SAME_PLACE < line.top - above[-1].bottom

    def starts_another(self, line: Line, gap: float) -> bool:
        """Outra linha com a letra do cabeçalho, mais afastada e com todas as colunas, abre outra tabela."""
        if not self.has_styled_header or line.style != self.entries[0].line.style:
            return False
        inner = [
            after.line.top - before.line.bottom
            for before, after in pairwise(self.entries[self.header_lines - 1 :][-LINES_PER_PAGE:])
            if not after.after_break
        ]
        return bool(inner) and gap > max(inner) + SAME_PLACE and len(line.words) > 1

    def _inherit(self, bound: Interval) -> None:
        """Sem espaço largo nesta linha, a divisão continua onde o texto segue alinhado."""
        inside = [at for at, corridor in enumerate(self.corridors) if _inside(corridor, bound)]
        if any(self.proven[at] for at in inside):
            return
        for edge in (1, 0):
            aligned = [at for at in inside if abs(self.corridors[at][edge] - bound[edge]) <= SAME_PLACE]
            if aligned:
                self.proven[aligned[-edge]] = True
                return
        for at in inside:
            self.proven[at] = True
            if self._is_aligned_with(self.entries[-1].line):
                return
            self.proven[at] = False

    def _is_aligned_with(self, line: Line) -> bool:
        """Compara a linha com as de cima, só nas colunas que já têm texto."""
        cells = self.cells(line)
        others = self.entries[self.header_lines : -1][-LINES_PER_PAGE:]
        if not others or len(cells) != len(self.edges):
            return False
        edges: list[list[Interval]] = [[] for _ in cells]
        for each in [*others, self.entries[-1]]:
            edges = _widen(edges, self.cells(each.line))
        return all(not column or _is_aligned(column) for column in edges)

    def words(self, line: Line) -> list[list[Word]]:
        """Palavras da linha em cada coluna."""
        bounds = self.bounds
        columns: list[list[Word]] = [[] for _ in range(len(bounds) + 1)]
        for word in line.words:
            columns[sum(start < word[2] - 0.01 for start, _ in bounds)].append(word)
        return columns

    def cells(self, line: Line) -> list[_Cell | None]:
        return [_cell(words) for words in self.words(line)]

    def is_headed_by(self, above: Line, first: Line) -> bool:
        """Um cabeçalho de colunas coladas não tem espaço largo, mas preenche e alinha todas elas."""
        if above.page != first.page or len(self.entries) < 2 or not self.bounds:
            return False
        if any(
            x0 < end - 0.01 and start + 0.01 < x1
            for _, x0, x1, _ in above.words
            for start, end in self.bounds
        ):
            return False
        cells = self.cells(above)
        return all(
            cell is not None and (not column or _is_aligned(_widen([column], [cell])[0]))
            for cell, column in zip(cells, self.edges, strict=True)
        )


def _cell(words: list[Word]) -> _Cell | None:
    if not words:
        return None
    return _Cell(
        " ".join(word[0] for word in words),
        words[0][1],
        words[-1][2],
        words[0][2] - words[0][1],
        words[-1][2] - words[-1][1],
        max(words[0][3], (words[0][2] - words[0][1]) / len(words[0][0])),
    )


def _merge(intervals: list[Interval]) -> list[Interval]:
    merged: list[Interval] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 0.01:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _proofs(line: Line, corridors: list[Interval]) -> list[bool]:
    """Um espaço largo prova a divisão quando só pode ser dela."""
    proven = [False] * len(corridors)
    for gap in _wide_gaps(line):
        inside = [at for at, corridor in enumerate(corridors) if _inside(corridor, gap)]
        if len(inside) == 1:
            proven[inside[0]] = True
    return proven


def _widen(edges: list[list[Interval]], cells: list[_Cell | None]) -> list[list[Interval]]:
    widened: list[list[Interval]] = []
    for column, cell in zip(edges, cells, strict=True):
        if cell is None:
            widened.append(column)
            continue
        values = (cell.x0, (cell.x0 + cell.x1) / 2, cell.x1)
        old = column or [(value, value) for value in values]
        widened.append(
            [(min(low, value), max(high, value)) for (low, high), value in zip(old, values, strict=True)]
        )
    return widened


def _is_aligned(column: list[Interval]) -> bool:
    return any(high - low <= SAME_PLACE for low, high in column)


def _grow(lines: Sequence[Line | None], start: int) -> _Region:
    region = _Region()
    first = lines[start]
    if first is None or not region.add(_Entry(start, first)):
        return region
    longest = 0.0
    measured = 0
    index = start + 1
    while index < len(lines):
        line, last = lines[index], region.entries[-1].line
        if line is None:
            break
        if line.page != last.page:
            resumed = _resume(lines, index, region)
            if resumed is None:
                break
            index = resumed
            continue
        gap = line.top - last.bottom
        # Longe das outras, a linha só entra se preencher mais de uma coluna, e com dúvida.
        is_far = measured > 1 and gap > 2 * max(longest, line.size)
        too_far = is_far and not _wide_gaps(line)
        # O texto depois da tabela costuma ter outro tamanho de letra.
        in_data = len(region.entries) > region.header_lines
        other_size = in_data and abs(line.size - last.size) > SAME_SIZE
        if (
            not too_far
            and not other_size
            and not region.starts_another(line, gap)
            and region.add(_Entry(index, line))
        ):
            if is_far:
                region.doubts.add(Doubt.LIMITS)
            longest, measured = max(longest, gap), measured + 1
            index += 1
            continue
        # O rodapé fica entre a tabela e a continuação dela.
        while index < len(lines) and (foot := lines[index]) and foot.page == last.page and foot.repeated:
            index += 1
        following = lines[index] if index < len(lines) else None
        if following is None or following.page == last.page:
            break
    return region


def _resume(lines: Sequence[Line | None], index: int, region: _Region) -> int | None:
    """Segue a tabela na página seguinte; devolve a próxima posição a ler."""
    last = region.entries[-1].line
    if not last.in_lower_half:
        return None
    first_page = region.entries[0].line.page
    beginning = [entry for entry in region.entries[:LINES_PER_PAGE] if entry.line.page == first_page]
    header = [entry.line for entry in _group(region, beginning).groups[0]]
    page = [line for line in lines[index : index + LINES_PER_PAGE] if line and line.page == last.page + 1]
    for at in range(len(page)):
        candidates = page[at : at + len(header)]
        if len(candidates) == len(header) and all(map(_is_same_line, header, candidates)):
            after = at + len(header)
            if after < len(page) and region.add(_Entry(index + after, page[after], after_break=True)):
                region.repeated_header.extend(range(index + at, index + after))
                return index + after + 1
            return None
        if not page[at].repeated:
            break
    for at, line in enumerate(page):
        is_header = region.has_styled_header and line.style == header[0].style
        filled = sum(cell is not None for cell in region.cells(line))
        if filled > 1 and not is_header and region.add(_Entry(index + at, line, after_break=True)):
            region.doubts.add(Doubt.CONTINUATION)
            return index + at + 1
        if not line.repeated:
            break
    return None


def _is_same_line(one: Line, other: Line) -> bool:
    return one.text == other.text and abs(one.words[0][1] - other.words[0][1]) <= SAME_PLACE


@dataclass(frozen=True)
class _Grouping:
    groups: list[list[_Entry]]
    is_certain: bool = True


def _group(region: _Region, entries: list[_Entry]) -> _Grouping:
    """Junta as linhas de texto que formam a mesma linha da tabela."""
    fit = _Fit(region, entries)
    gaps = fit.gaps
    size = max(entry.line.size for entry in entries)
    limit = PARAGRAPH_GAP * size
    base = min((gap for gap in gaps if gap is not None and gap <= limit), default=0)
    overlaps = base < -size / 4
    joined = [False] + [gap is not None and gap <= min(limit, base + SAME_PLACE) for gap in gaps]
    header = min(region.header_lines, len(entries))
    # O cabeçalho quebrado se separa do resto pela letra; se o espaço é o mesmo, fica a dúvida.
    wrapped = [at for at in range(1, header) if joined[at]]
    header_is_clear = all(fit.can_continue(at) and not fit.may_split_word(at) for at in wrapped)
    if header > 1 and header < len(entries) and joined[header]:
        header_is_clear = False

    near = [at for at in range(header, len(entries)) if joined[at]]
    continued = [at for at in near if fit.can_continue(at)]
    repeated = [at for at in near if fit.repeats_start(at)]
    shown = [at for at in continued if fit.has_empty(at) or fit.starts_lower(at)]
    # Uma linha completa que caberia na de cima mostra que o espaço pequeno já separa linhas.
    full = [at for at in near if not fit.has_empty(at)]
    plain = [at for at in full if not fit.starts_lower(at)]
    is_denied = any(at not in continued for at in full)
    has_breaks = any(not joined[at] and gaps[at - 1] is not None for at in range(header + 1, len(entries)))
    are_proven = _are_rows_proven(gaps, joined, header, region.has_styled_header) and bool(continued)
    # O cabeçalho tão perto quanto as linhas mostra que o espaço pequeno separa linhas.
    are_close = region.has_styled_header and header < len(entries) and joined[header]
    whole = {*plain, *repeated}
    seem_rows = is_denied or are_close or len(whole) > len(set(shown) - whole)
    if are_proven or (shown and has_breaks and not seem_rows):
        is_whole = len(continued) == len(near) and not repeated and not any(map(fit.may_split_word, near))
        return _Grouping(_cut(entries, joined), is_whole and header_is_clear and not overlaps)
    # Uma linha só: abaixo da primeira, longe do cabeçalho, tudo é continuação.
    follows = len(near) == len(entries) - header - 1 and continued == near
    if near and follows and (fit.is_prose(header) or all(map(fit.is_lower, near))):
        return _Grouping(_cut(entries, joined), is_certain=False)
    # Cada linha de texto é uma linha da tabela, com dúvida se alguma pode ser o resto da de cima.
    ambiguous = (
        any(fit.has_empty(at) or not is_denied for at in shown)
        or (has_breaks and near and not is_denied)
        or (near and follows)
        or fit.is_prose(header)
        or any(fit.is_lower(at) or fit.goes_on_lower(at) for at in near)
    )
    rows = [at < header and joined[at] for at in range(len(entries))]
    return _Grouping(_cut(entries, rows), not ambiguous and header_is_clear and not overlaps)


def _are_rows_proven(gaps: Sequence[float | None], joined: list[bool], header: int, styled: bool) -> bool:
    """Espaços de dois tamanhos, o maior deles repetido, separam as linhas da tabela."""
    # Sem letra própria, a linha encostada na primeira pode ser o resto do cabeçalho.
    if header >= len(joined) or (styled and joined[header]) or not any(joined[header:]):
        return False
    wide = sorted(
        gap for at, gap in enumerate(gaps, 1) if at >= header and not joined[at] and gap is not None
    )
    return any(after - before <= SAME_PLACE for before, after in pairwise(wide))


class _Fit:
    """Diz, pela largura das colunas, se uma linha de texto pode ser o resto da de cima."""

    def __init__(self, region: _Region, entries: list[_Entry]) -> None:
        self.cells = [region.cells(entry.line) for entry in entries]
        self.spaces = [entry.line.space for entry in entries]
        self.gaps = [
            None if after.after_break else after.line.top - before.line.bottom
            for before, after in pairwise(entries)
        ]
        self.widest = [
            max((cell.width for cell in column if cell), default=0)
            for column in zip(*self.cells, strict=True)
        ]

    def can_continue(self, at: int) -> bool:
        """Toda célula tem outra logo acima, onde a primeira palavra não cabia mais."""
        return all(
            cell is None or (above is not None and self._breaks(above, cell, self.spaces[at], widest))
            for above, cell, widest in zip(self.cells[at - 1], self.cells[at], self.widest, strict=True)
        )

    @staticmethod
    def _breaks(above: _Cell, cell: _Cell, space: float, widest: float) -> bool:
        # Dois números, ou duas células iguais, são valores seguidos da coluna.
        if above.text == cell.text:
            return False
        if NUMBER.fullmatch(above.text) and NUMBER.fullmatch(cell.text):
            return False
        return above.width + space + cell.first_word > widest - SAME_PLACE / 2

    def repeats_start(self, at: int) -> bool:
        """Células que começam com a mesma palavra parecem valores seguidos da coluna."""
        return any(
            above and cell and above.text.split()[0] == cell.text.split()[0]
            for above, cell in zip(self.cells[at - 1], self.cells[at], strict=True)
        )

    def may_split_word(self, at: int) -> bool:
        return any(
            above and cell and _may_be_one_word(above, cell, widest)
            for above, cell, widest in zip(self.cells[at - 1], self.cells[at], self.widest, strict=True)
        )

    def goes_on_lower(self, at: int) -> bool:
        """A primeira coluna segue em minúscula sob uma linha incompleta: pode ser uma célula centralizada."""
        first = self.cells[at][0]
        return first is not None and first.text[0].islower() and self.has_empty(at - 1)

    def has_empty(self, at: int) -> bool:
        return any(cell is None for cell in self.cells[at])

    def is_lower(self, at: int) -> bool:
        return all(cell is None or cell.text[0].islower() for cell in self.cells[at])

    def starts_lower(self, at: int) -> bool:
        return any(cell is not None and cell.text[:1].islower() for cell in self.cells[at])

    def is_even(self, header: int) -> bool:
        """O título encostado no texto não o separa; um espaço de outro tamanho, sim."""
        spaces = [gap for gap in self.gaps[max(header - 1, 0) :] if gap is not None]
        return not spaces or max(spaces) - min(spaces) <= SAME_PLACE

    def is_prose(self, header: int) -> bool:
        """Texto corrido: em todas as colunas, frases que seguem na linha de baixo."""
        data = range(header, len(self.cells))
        # Numa tabela, a célula curta acaba antes da vizinha; no texto corrido, só a última linha acaba.
        ended = [at for at in data if self.has_empty(at)]
        if ended and ended[0] + len(ended) < len(self.cells):
            return False
        following = [at for at in data[1:] if self.can_continue(at)]
        if len(data) < 3 or len(following) * 2 < len(data) - 1:
            return False
        for column in range(len(self.widest)):
            texts = [cell.text for at in data if (cell := self.cells[at][column])]
            # Linhas de um texto não se repetem; valores de uma coluna, sim.
            if len(set(texts)) < len(texts):
                return False
            if median(len(text.split()) for text in texts or [""]) < PHRASE_WORDS:
                return False
            if sum(text[0].islower() for text in texts) * 2 < len(texts) - 1:
                return False
        return True


def _may_be_one_word(above: _Cell, below: _Cell, width: float) -> bool:
    """Uma palavra maior que a coluna é cortada na beirada, sem hífen: não dá para saber se é uma só."""
    return (
        (below.text[0].islower() or above.text[-1].isupper() or _is_same_code(above.text, below.text))
        and above.last_word + below.first_word > width
        and above.width + below.letter > width + 0.01
    )


def _is_same_code(above: str, below: str) -> bool:
    """Data, valor, e-mail ou código que segue embaixo: a quebra não fica entre duas letras."""
    start, end = above.split()[-1], below.split()[0]
    has_numbers = all(re.search(r"\d", part) for part in (start, end))
    return has_numbers or not (start[-1].isalpha() and end[0].isalpha())


def _cut(entries: list[_Entry], joined: list[bool]) -> list[list[_Entry]]:
    groups: list[list[_Entry]] = []
    for entry, joins in zip(entries, joined, strict=True):
        if joins:
            groups[-1].append(entry)
        else:
            groups.append([entry])
    return groups


def _read(lines: Sequence[Line | None], region: _Region) -> FoundTable | NotTable | None:
    if not region.bounds or len(region.entries) < 2:
        return None
    grouping = _group(region, region.entries)
    groups = grouping.groups
    rows = [_row(region, group) for group in groups]
    spaces = [
        (_space_before(group, above), "" in row)
        for above, group, row in zip(groups[:-1], groups[1:], rows[1:], strict=True)
    ]
    # As linhas completas mostram o espaço de verdade; na falta delas, valem todas.
    full = [space for space, has_empty in spaces if space is not None and not has_empty]
    known = full or [space for space, _ in spaces if space is not None]
    usual = median(known) if known else 0.0

    def is_apart(at: int) -> bool:
        space = _space_before(groups[at], groups[at - 1])
        return space is not None and abs(space - usual) > SAME_PLACE

    # Um parágrafo curto depois da tabela pode caber na primeira coluna, mas vem em outra distância.
    while len(rows) > 2 and _filled(rows[-1]) == 1 and rows[-1][0] and is_apart(len(groups) - 1):
        rows.pop()
        groups.pop()
    kept = [entry for group in groups for entry in group]
    grouping = _group(region, kept)
    groups, rows = grouping.groups, [_row(region, group) for group in grouping.groups]

    if len(rows) < 2:
        return None
    header, data = rows[0], rows[1:]
    style = groups[0][0].line.style
    styled = style != Counter(group[0].line.style for group in groups[1:]).most_common(1)[0][0]
    # Sem letra própria no cabeçalho, duas colunas são também "rótulo e valor", e duas linhas provam pouco.
    loose = _has_loose_columns(region, kept)
    if not styled:
        if len(kept) == 2 and not _is_proven_by_two(region, kept):
            return None
        if len(header) == 2 and not loose and not _has_loose_header(lines, region, kept[0]):
            return _text_shape(lines, region, kept, rows, styled) or NotTable.NO_HEADER
    shape = _text_shape(lines, region, kept, rows, styled)
    if shape:
        return shape

    doubts = set(region.doubts)
    if (
        "" in header
        or not (styled or _names_columns(header, data))
        or (styled and any(group[0].line.style == style for group in groups[1:-1]))
        or (len(data) <= SIGNATURE_ROWS and all(map(FULL_NAME.fullmatch, header)))
        or _repeats_across(data)
    ):
        doubts.add(Doubt.HEADER)
    if not grouping.is_certain or len(data) < 2 or any(_filled(row) == 1 for row in rows) or _has_rule(rows):
        doubts.add(Doubt.ROWS)
    if loose:
        doubts.add(Doubt.COLUMNS)
    # O parágrafo depois da tabela pode ter, por acaso, um espaço comum em cada divisão.
    reads_on = not _wide_gaps(groups[-1][0].line)
    sticks_out = _right(groups[-1]) > max(map(_right, groups[:-1])) + kept[0].line.size
    if (
        (("" in rows[-1] or reads_on) and is_apart(len(groups) - 1))
        or (reads_on and sticks_out)
        or _touches_text(lines, region, kept, usual, styled)
    ):
        doubts.add(Doubt.LIMITS)
    if any(group[0].after_break and may_be_split(row, data) for group, row in zip(groups, rows, strict=True)):
        doubts.add(Doubt.CONTINUATION)

    used = sorted(
        [entry.index for entry in kept] + [at for at in region.repeated_header if at < kept[-1].index]
    )
    return FoundTable(
        tuple(rows),
        tuple(group[0].line.page for group in groups),
        "\n".join(line.text for at in used if (line := lines[at])),
        tuple(doubt for doubt in Doubt if doubt in doubts),
        tuple(used),
    )


def _text_shape(
    lines: Sequence[Line | None],
    region: _Region,
    kept: list[_Entry],
    rows: list[tuple[str, ...]],
    styled: bool,
) -> NotTable | None:
    """Reconhece, pela forma inteira, o texto que só parece tabela."""
    header, data = rows[0], rows[1:]
    if all(entry.line.repeated for entry in kept):
        return NotTable.LETTERHEAD
    fit = _Fit(region, kept)
    if fit.is_even(region.header_lines) and fit.is_prose(region.header_lines):
        return NotTable.PROSE
    leaders = [found[1] for entry in kept if (found := LEADER.fullmatch(entry.line.text))]
    if not styled and len(leaders) * 2 > len(data) and _are_page_numbers(leaders):
        return NotTable.SUMMARY
    marks = [found[0] if (found := MARKER.match(row[0])) else "" for row in rows if row[0]]
    if marks and all(marks) and len({_kind(mark) for mark in marks}) == 1:
        if len(header) == 2:
            return NotTable.LIST
        if len(header) == 3 and _are_page_numbers([row[-1] for row in rows]):
            return NotTable.SUMMARY
    above = lines[kept[0].index - 1] if kept[0].index else None
    signed = above and SIGNING_LINE.fullmatch(above.text) and len(above.words) == len(header)
    has_names = all(map(FULL_NAME.fullmatch, header)) and _repeats_across(data)
    if len(data) <= SIGNATURE_ROWS and (signed or has_names):
        return NotTable.SIGNATURES
    return None


def _are_page_numbers(values: list[str]) -> bool:
    return all(value.isdecimal() for value in values) and values == sorted(values, key=int)


def _is_labeled(region: _Region) -> bool:
    """Um "Nome: Joana" não precisa de conferência."""
    labels = [cell.text for entry in region.entries if (cell := region.cells(entry.line)[0])]
    return len(region.bounds) == 1 and sum(label.endswith(":") for label in labels) * 2 > len(labels)


def _kind(mark: str) -> str:
    return re.sub(r"[a-zA-Z]+", "a", re.sub(r"\d+", "0", mark))


def _repeats_across(data: list[tuple[str, ...]]) -> bool:
    """Numa assinatura, "Casa 10" e "Casa 12" ficam lado a lado; numa tabela, um embaixo do outro."""

    def label(cell: str) -> str:
        found = re.fullmatch(r"(\D*[^\W\d]\D*)\d.*", cell)
        return found[1] if found else ""

    if not 1 < len(data) <= SIGNATURE_ROWS:
        return False
    return any(
        label(row[0])
        and len({label(cell) for cell in row}) == 1
        and any(label(other[0]) != label(row[0]) for other in data)
        for row in data
    )


def _has_rule(rows: list[tuple[str, ...]]) -> bool:
    """Um traço desenhado com letras não é uma linha de valores."""
    return any(not re.search(r"\w", "".join(row)) for row in rows)


def _has_loose_header(lines: Sequence[Line | None], region: _Region, first: _Entry) -> bool:
    """Linhas com outra letra logo acima, com texto dos dois lados de cada divisão, mesmo desalinhado."""
    below = first.line
    words: list[Interval] = []
    for line in reversed(lines[max(first.index - HEADER_LINES, 0) : first.index]):
        if line is None or line.page != below.page or line.style == first.line.style:
            break
        if below.top - line.bottom > 2 * below.size:
            break
        words.extend((x0, x1) for _, x0, x1, _ in line.words)
        below = line
    covered = _merge([*region.covered, *words])
    free = [(before[1], after[0]) for before, after in pairwise(covered)]
    divisions = [
        gap
        for bound in region.bounds
        for gap in free
        if _inside(gap, bound) and gap[1] - gap[0] > WIDE_GAP * first.line.space
    ]
    edges = [0.0, *(start for start, _ in divisions), float("inf")]
    return len(divisions) == len(region.bounds) and all(
        any(left < x1 <= right + 0.01 for _, x1 in words) for left, right in pairwise(edges)
    )


def _is_proven_by_two(region: _Region, entries: list[_Entry]) -> bool:
    """Duas linhas bastam se alinham em todas as colunas, com vãos que um texto justificado não tem."""
    first, last = entries[0].line, entries[-1].line
    cells = [cell for cell in region.cells(first) if cell]
    return (
        len(cells) == len(region.edges)
        and not all(_is_even(line, _gaps(line.words)) for line in (first, last))
        and all(map(_is_aligned, _widen(region.edges, list(cells))))
        and all(
            any(end - start > line.size and _inside(bound, (start, end)) for start, end in _wide_gaps(line))
            for line in (first, last)
            for bound in region.bounds
        )
    )


def _row(region: _Region, group: list[_Entry]) -> tuple[str, ...]:
    lines = [region.cells(entry.line) for entry in group]
    return tuple(" ".join(cell.text for cell in column if cell) for column in zip(*lines, strict=True))


def _space_before(group: list[_Entry], above: list[_Entry]) -> float | None:
    """Espaço entre duas linhas da tabela; na virada de página não há o que medir."""
    return None if group[0].after_break else group[0].line.top - above[-1].line.bottom


def _filled(row: tuple[str, ...]) -> int:
    return sum(map(bool, row))


def _right(group: list[_Entry]) -> float:
    return max(entry.line.words[-1][2] for entry in group)


def _names_columns(header: tuple[str, ...], data: list[tuple[str, ...]]) -> bool:
    """Sem letra própria, o cabeçalho aparece por não ter número onde todas as linhas têm."""
    numeric: list[bool] = []
    for name, *values in zip(header, *data, strict=True):
        written = [value for value in values if re.search(r"\w", value)]
        has_numbers = bool(written) and all(re.search(r"\d", value) for value in written)
        numeric.append(has_numbers and not re.search(r"\d", name))
    return any(numeric) and not all(numeric)


def _has_loose_columns(region: _Region, entries: list[_Entry]) -> bool:
    """Procura, dentro das células, sinais de uma divisão que não foi feita."""
    bounds = region.bounds
    joined = sum(bool(JOINED_WORDS.search(entry.line.text)) for entry in entries)
    names = entries[: region.header_lines]
    glued_name = any(JOINED_WORDS.search(entry.line.text) for entry in names)
    if joined > 1 or glued_name or any(entry.line.has_joined_words for entry in entries):
        return True
    for entry in entries:
        if any(len(words) > 1 and _wide_gaps(entry.line, words) for words in region.words(entry.line)):
            return True
        # O "R$" no fim da célula é do valor da coluna seguinte.
        if any(words and words[-1][0] == "R$" for words in region.words(entry.line)):
            return True
        # Sem espaço largo, o texto desalinhado da coluna é uma frase que passa de uma para a outra.
        wide = _wide_gaps(entry.line)
        cells = region.cells(entry.line)
        for at, bound in enumerate(bounds):
            left, right = cells[at], cells[at + 1]
            if left and right and not any(_inside(bound, gap) for gap in wide):
                sides = zip((left, right), region.edges[at : at + 2], strict=True)
                if not all(_is_aligned(_widen([edges], [cell])[0]) for cell, edges in sides):
                    return True
    data = entries[region.header_lines :]
    # O espaço largo que só o cabeçalho tem pode ser do título, e não da coluna.
    for bound in bounds:
        if not any(_inside(bound, gap) for entry in data for gap in _wide_gaps(entry.line)):
            return True
    return any(
        _may_divide(region, entries, corridor)
        for corridor, proven in zip(region.corridors, region.proven, strict=True)
        if not proven
    )


def _may_divide(region: _Region, entries: list[_Entry], corridor: Interval) -> bool:
    """Diz se a faixa livre, sem espaço largo, separa dois textos alinhados desde o cabeçalho."""
    at = sum(start < corridor[0] for start, _ in region.bounds)
    edges: list[list[Interval]] = [[], []]
    divided = 0
    spaces: list[float] = []
    here: list[float] = []
    for order, entry in enumerate(entries):
        spaces += [end - start for words in region.words(entry.line) for start, end in _gaps(words)]
        words = region.words(entry.line)[at]
        before = _cell([word for word in words if word[2] <= corridor[0] + 0.01])
        after = _cell([word for word in words if word[1] >= corridor[1] - 0.01])
        if before and after:
            edges = _widen(edges, [before, after])
            divided += 1
            here.append(after.x0 - before.x1)
        elif order == 0:
            return False
    # Entre palavras da mesma frase, o espaço é o mesmo das outras frases da tabela.
    others = Counter(spaces) - Counter(here)
    is_other_space = bool(others) and abs(median(here) - median(others.elements())) > SAME_SPACE * median(
        here
    )
    return divided > 1 and (is_other_space or all(map(_is_aligned, edges)))


def _touches_text(
    lines: Sequence[Line | None], region: _Region, kept: list[_Entry], usual: float, styled: bool
) -> bool:
    """Procura texto tão perto quanto uma linha da tabela, que pode ser parte dela."""
    first, last = kept[0].line, kept[-1].line
    left = min(entry.line.words[0][1] for entry in kept)

    def can_belong(line: Line | None, neighbor: Line) -> bool:
        return (
            line is not None
            and line.page == neighbor.page
            and (neighbor.repeated or not line.repeated)
            and max(line.top, neighbor.top) - min(line.bottom, neighbor.bottom) <= usual + SAME_PLACE
            and line.words[0][1] >= left - SAME_PLACE
            and abs(line.size - neighbor.size) <= SAME_SIZE
        )

    above = lines[kept[0].index - 1] if kept[0].index else None
    below = lines[kept[-1].index + 1] if kept[-1].index + 1 < len(lines) else None
    # Sobre um cabeçalho com letra própria, só preocupa a linha com a mesma letra.
    is_other_text = styled and above is not None and above.style != first.style
    if (can_belong(above, first) and not is_other_text) or can_belong(below, last):
        return True
    # Mais longe, só preocupa o que continua a primeira coluna com a mesma letra, como um "Total" sozinho.
    return (
        below is not None
        and below.page == last.page
        and below.style == last.style
        and abs(below.words[0][1] - left) <= SAME_PLACE
        and below.words[-1][2] <= region.bounds[0][1]
    )
