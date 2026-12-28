import hashlib
import io
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Any, Literal

import pytest
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, PageBreak, Paragraph, SimpleDocTemplate, Table, TableStyle

from atrio_worker.ingestion import Block, Document, Doubt, NotTable, RefusedTable, SkipReason, read_pdf

WIDTH, HEIGHT = A4
ALIGNMENTS: dict[str, Literal[0, 1, 2]] = {"LEFT": 0, "CENTER": 1, "RIGHT": 2}
Rows = list[list[str]]
Mark = tuple[float, float, str]
LONG = (
    "O morador avisa a portaria com antecedencia sempre que receber uma visita para o fim de semana inteiro."
)


def grid(
    rows: Rows,
    widths: list[float],
    *,
    font: str = "Helvetica",
    bold: str | None = "Helvetica-Bold",
    size: float = 10,
    align: str = "LEFT",
    first_align: str = "LEFT",
    valign: str = "TOP",
    padding: float = 3,
    side: float = 6,
    right_side: float | None = None,
    borders: bool = False,
    repeat: int = 1,
) -> Flowable:
    cells = [
        [
            Paragraph(
                text,
                ParagraphStyle(
                    "cell",
                    fontName=bold if bold and at == 0 else font,
                    fontSize=size,
                    leading=size * 1.2,
                    alignment=ALIGNMENTS[align if column else first_align],
                ),
            )
            for column, text in enumerate(row)
        ]
        for at, row in enumerate(rows)
    ]
    style: list[Any] = [
        ("VALIGN", (0, 0), (-1, -1), valign),
        ("TOPPADDING", (0, 0), (-1, -1), padding),
        ("BOTTOMPADDING", (0, 0), (-1, -1), padding),
        ("LEFTPADDING", (0, 0), (-1, -1), side),
        ("RIGHTPADDING", (0, 0), (-1, -1), side if right_side is None else right_side),
    ]
    if borders:
        style.append(("GRID", (0, 0), (-1, -1), 0.5, colors.black))
    return Table(cells, colWidths=widths, repeatRows=repeat, hAlign="LEFT", style=TableStyle(style))


def text(content: str) -> Flowable:
    return Paragraph(content, ParagraphStyle("text", fontSize=11, leading=15, spaceBefore=8, spaceAfter=12))


def read(*story: Flowable, header: Callable[[Canvas], None] | None = None) -> Document:
    buffer = io.BytesIO()

    def paper(canvas: Canvas, _: object) -> None:
        if header:
            header(canvas)

    SimpleDocTemplate(buffer, pagesize=A4, topMargin=80, invariant=1).build(
        list(story), onFirstPage=paper, onLaterPages=paper
    )
    return read_pdf(buffer.getvalue())


def drawn(*marks: Mark, bold: tuple[float, ...] = ()) -> Document:
    """Escreve cada texto em (x, altura); as alturas em `bold` saem em negrito."""
    return drawn_pages((list(marks), bold))


def drawn_pages(*pages: tuple[list[Mark], tuple[float, ...]]) -> Document:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4, invariant=1)
    for marks, bold in pages:
        for x, top, content in marks:
            canvas.setFont("Helvetica-Bold" if top in bold else "Helvetica", 11)
            canvas.drawString(x, HEIGHT - top, content)
        canvas.showPage()
    canvas.save()
    return read_pdf(buffer.getvalue())


def tables(document: Document) -> list[Block]:
    return [block for block in document.blocks if block.kind == "table"]


def as_rows(rows: Rows) -> tuple[tuple[str, ...], ...]:
    return tuple(map(tuple, rows))


def assert_no_word_is_lost(document: Document) -> None:
    written = Counter(" ".join(page.text for page in document.pages).split())
    kept = Counter(" ".join(block.source_text or block.text for block in document.blocks).split())
    assert kept == written


def columns(*rows: tuple[str, ...], xs: tuple[float, ...], top: float = 100, step: float = 24) -> list[Mark]:
    return [
        (x, top + step * at, content)
        for at, row in enumerate(rows)
        for x, content in zip(xs, row, strict=True)
        if content
    ]


THREE = (70.0, 200.0, 330.0)
SERVICES = [
    ["Servico", "Prazo combinado", "Responsavel"],
    ["Limpeza da caixa de agua e dos reservatorios", "10 dias", "Empresa contratada pela administradora"],
    ["Poda", "5 dias corridos depois do pedido", "Jardineiro"],
    ["Troca de lampadas", "1 dia", "Zelador ou porteiro que estiver de plantao"],
]
PRICES = [
    ["Item", "Qtd", "Valor", "Total"],
    ["Cadeira", "10", "35,00", "350,00"],
    ["Mesa de madeira", "2", "1.200,00", "2.400,00"],
    ["Toalha", "", "9,90", "99,00"],
    ["Vaso grande", "4", "80,00", "320,00"],
]


@pytest.mark.parametrize(
    ("font", "bold", "size"),
    [("Times-Roman", "Times-Bold", 8), ("Courier", "Courier-Bold", 9), ("Helvetica", "Helvetica-Bold", 13)],
)
@pytest.mark.parametrize("widths", [[110, 150, 120], [180, 90, 160]])
def test_reads_wrapped_cells_with_other_widths_and_fonts(
    widths: list[float], font: str, bold: str, size: float
) -> None:
    document = read(text(LONG), grid(SERVICES, widths, font=font, bold=bold, size=size), text(LONG))

    assert [block.kind == "table" for block in document.blocks] == [False, True, False]
    [table] = tables(document)
    assert (table.rows, table.doubts) == (as_rows(SERVICES), ())
    assert_no_word_is_lost(document)


@pytest.mark.parametrize("align", ["LEFT", "CENTER", "RIGHT"])
@pytest.mark.parametrize("bold", ["Helvetica-Bold", None])
def test_reads_any_alignment_and_keeps_empty_cells_in_place(align: str, bold: str | None) -> None:
    [table] = tables(read(text(LONG), grid(PRICES, [120, 60, 80, 90], align=align, bold=bold)))

    assert (table.rows, table.doubts) == (as_rows(PRICES), ())


def test_reads_columns_separated_by_no_more_than_a_space() -> None:
    rows = [
        ["Local", "Medido", "Nota"],
        ["Casa de bombas nova", "1.250,00", "Trocar"],
        ["Hall", "80,00", "Boa"],
        ["Garagem do subsolo", "99.120,00", "Pintar"],
    ]
    [table] = tables(read(grid(rows, [102, 49, 60], side=0)))

    assert (table.rows, table.doubts) == (as_rows(rows), ())


def test_reads_two_columns_under_a_bold_header() -> None:
    rows = [["Ambiente", "Horario"], ["Piscina", "Das 8h as 20h"], ["Quadra", "Livre"], ["Sauna", "A noite"]]
    [table] = tables(read(text(LONG), grid(rows, [150, 150]), text("Fim.")))

    assert (table.rows, table.doubts) == (as_rows(rows), ())


COMMON_WORDS: dict[str, Rows] = {
    "two short words": [
        ["Valor", "Prazo"],
        ["nao ha", "30 dias"],
        ["sob consulta", "dia util"],
        ["sem multa", "15 dias"],
        ["com multa", "ver ata"],
        ["nao ha", "30 dias"],
    ],
    "one word in lowercase": [
        ["Vaga", "Situacao"],
        *[[f"Vaga {n}", "livre" if n % 3 else "ocupada"] for n in range(10, 18)],
    ],
    "rules": [["Area", "Animais"], ["Piscina", "proibido"], ["Quadra", "proibido"], ["Salao", "permitido"]],
    "same value in every row": [
        ["Area", "Prazo"],
        *[[area, "imediato"] for area in ("Hall", "Muro", "Teto")],
    ],
    "three columns in lowercase": [
        ["Mes", "Situacao", "Multa"],
        *[[month, "pago", "nao"] for month in ("Janeiro", "Fevereiro", "Marco")],
    ],
    "phrases in lowercase": [
        ["Area", "Regra"],
        ["Piscina", "nao se aplica"],
        ["Quadra", "nao se aplica"],
        ["Salao", "so com reserva"],
    ],
    "roles": [["Quem pede", "Quem aprova"], ["Sindico", "Administradora"], ["Morador", "Sindico"]],
    "substitutes": [["Funcao", "Substituto"], ["Sindico", "Subsindico"], ["Zelador", "Porteiro"]],
    "parties": [["Quem recebe", "Quem paga"], ["Locador", "Locatario"], ["Dono", "Inquilino"]],
    "roles in three columns": [
        ["Servico", "Quem autoriza", "Quem acompanha"],
        ["Obra", "Conselho", "Zelador"],
        ["Sindico", "Administradora", "Conselheiro"],
    ],
    "ellipsis in a cell": [
        ["Mes", "Motivo", "Pago"],
        ["Jan", "Conforme ata\u2026", "sim"],
        ["Fev", "Conforme ata......", "nao"],
        ["Mar", "Acordo", "sim"],
    ],
    "abbreviated number": [["N.", "Morador", "Valor"], ["1", "Joana", "10,00"], ["2", "Rui", "20,00"]],
    "numbered rows": [["N.", "Morador"], ["1.", "Joana Prates"], ["2.", "Rui Costa"], ["3.", "Ana Dias"]],
    "space to sign": [["Casa", "Morador", "Assinatura"], *[[f"{n}", "Rui", "_" * 12] for n in range(1, 4)]],
}


@pytest.mark.parametrize("padding", [1, 3, 6])
@pytest.mark.parametrize("case", COMMON_WORDS)
def test_common_words_do_not_hide_a_table_proven_by_its_columns(case: str, padding: float) -> None:
    rows = COMMON_WORDS[case]
    document = read(text(LONG), grid(rows, [130.0] * len(rows[0]), padding=padding), text(LONG))

    [table] = tables(document)
    assert table.rows == as_rows(rows)
    assert set(table.doubts) <= {Doubt.ROWS, Doubt.HEADER}
    assert_no_word_is_lost(document)


def test_lowercase_values_do_not_hide_a_table_of_many_pages() -> None:
    rows = [["Vaga", "Situacao"], *[[f"Vaga {n}", "ocupada" if n % 4 else "livre"] for n in range(1, 80)]]
    [table] = tables(read(grid(rows, [150, 150], padding=6)))

    assert table.rows == as_rows(rows)
    assert len(set(table.row_pages)) > 1


def test_a_table_with_a_single_row_is_kept_and_marked() -> None:
    rows = [["Taxa", "Situacao"], ["Fundo de obras", "Aprovada"]]
    [table] = tables(read(text(LONG), grid(rows, [150, 150]), text(LONG)))

    assert (table.rows, table.doubts) == (as_rows(rows), (Doubt.ROWS,))


ACCOUNTS = [
    ("Conta", "Dono", "Valor"),
    ("Agua", "Rui", "10,00"),
    ("Luz", "Ana", "20,00"),
    ("Gas", "Eva", "30,00"),
]


@pytest.mark.parametrize("step", [14, 18, 24])
@pytest.mark.parametrize("bold", [(100.0,), ()])
def test_a_total_set_apart_does_not_join_the_rows_above(step: float, bold: tuple[float, ...]) -> None:
    total = ("Total", "Todos", "60,00")
    marks = [*columns(*ACCOUNTS, xs=THREE, step=step), *columns(total, xs=THREE, top=112 + step * 4)]

    [table] = tables(drawn(*marks, bold=bold))

    assert table.rows == (*ACCOUNTS, total)


@pytest.mark.parametrize("bold", [(100.0,), ()])
@pytest.mark.parametrize("total", [("Total", "", "60,00"), ("Total", "Todos", "60,00")])
def test_a_total_far_from_the_rows_stays_in_the_table_with_a_doubt(
    total: tuple[str, ...], bold: tuple[float, ...]
) -> None:
    marks = [*columns(*ACCOUNTS, xs=THREE, step=14), *columns(total, xs=THREE, top=185)]

    [table] = tables(drawn(*marks, (70, 230, "Nada mais."), bold=bold))

    assert table.rows == (*ACCOUNTS, total)
    assert Doubt.LIMITS in table.doubts


@pytest.mark.parametrize("distance", [24, 30, 40])
def test_a_lone_total_apart_from_the_rows_is_never_cut_in_silence(distance: float) -> None:
    marks = [*columns(*ACCOUNTS, xs=THREE, step=14), (70, 142 + distance, "Total")]
    document = drawn(*marks, bold=(100,))

    [table] = tables(document)

    assert table.rows[:4] == tuple(ACCOUNTS)
    assert Doubt.LIMITS in table.doubts
    assert_no_word_is_lost(document)


# No segundo caso, os vãos do cabeçalho são iguais, como num texto justificado.
@pytest.mark.parametrize("xs", [THREE, (70.0, 132.4, 215.8)])
def test_two_aligned_rows_far_apart_in_every_column_are_a_marked_table(xs: tuple[float, ...]) -> None:
    rows = [("Item", "Unidade", "Permitido"), ("1.", "Casa 1", "Sim")]

    [table] = tables(drawn(*columns(*rows, xs=xs)))

    assert table.rows == tuple(rows)
    assert table.doubts


@pytest.mark.parametrize("step", [14, 18, 24])
@pytest.mark.parametrize("xs", [THREE, (70.0, 170.0, 280.0)])
def test_two_tables_close_to_each_other_stay_apart(step: float, xs: tuple[float, ...]) -> None:
    other = [("Vaga", "Bloco", "Morador"), ("1", "Norte", "Joana"), ("2", "Sul", "Joao")]
    start = 110 + step * 4
    marks = [*columns(*ACCOUNTS, xs=THREE, step=step), *columns(*other, xs=xs, top=start, step=step)]

    document = drawn(*marks, bold=(100, start))

    assert [table.rows for table in tables(document)] == [tuple(ACCOUNTS), tuple(other)]


@pytest.mark.parametrize("step", [14, 18, 24])
def test_two_close_tables_without_a_styled_header_are_marked(step: float) -> None:
    other = [("Vaga", "Bloco", "Morador"), ("1", "Norte", "Joana"), ("2", "Sul", "Joao")]
    marks = [
        *columns(*ACCOUNTS, xs=THREE, step=step),
        *columns(*other, xs=THREE, top=110 + step * 4, step=step),
    ]

    document = drawn(*marks)

    assert sum((table.rows for table in tables(document)), ()) == (*ACCOUNTS, *other)
    assert all(table.doubts for table in tables(document))


SIGNATURES = [
    [("Joana Prates", "Joao Silva"), ("Tesoureira", "Conselheiro fiscal"), ("Casa 10", "Casa 12")],
    [("Joana Prates", "Joao Silva"), ("Zeladora", "Porteiro"), ("Doc 1", "Doc 2")],
    [("Joana Prates", "Joao Silva"), ("Zeladora", "Porteiro")],
    [("JOANA PRATES", "RUI DA COSTA"), ("Zeladora", "Porteiro"), ("Bloco Norte", "Bloco Sul")],
    [("Rui", "Ana"), ("Zeladora", "Porteiro"), ("Casa 10", "Casa 12")],
]


@pytest.mark.parametrize("step", [14, 24])
@pytest.mark.parametrize("rows", SIGNATURES)
def test_signatures_with_any_role_are_never_a_certain_table(rows: list[tuple[str, ...]], step: float) -> None:
    document = drawn(*columns(*rows, xs=(70, 300), step=step), bold=(100,))

    assert all(Doubt.HEADER in table.doubts for table in tables(document))
    assert_no_word_is_lost(document)


def drawn_rows(rows: list[tuple[str, ...]], bold: tuple[int, ...], step: float = 20) -> Document:
    marks = columns(*rows, xs=(70, 200, 330), step=step)
    return drawn(*marks, bold=tuple(100 + step * at for at in bold))


@pytest.mark.parametrize("bold", [(0, 4), (4,), (0,)])
def test_a_total_in_bold_is_the_last_row(bold: tuple[int, ...]) -> None:
    rows = [
        ("Conta", "Dono", "Valor"),
        ("Agua", "Rui", "10,00"),
        ("Luz", "Ana", "20,00"),
        ("Gas", "Eva", "30,00"),
        ("Total", "Todos", "60,00"),
    ]
    [table] = tables(drawn_rows(rows, bold))

    assert (table.rows, table.doubts) == (tuple(rows), ())


def test_columns_that_touch_each_other_are_marked() -> None:
    rows = [("Item", "Prazo"), ("Portao", "2 dias"), ("Bomba", "3 dias"), ("Muro", "4 dias")]
    marks = columns(*rows, xs=(70, 160))
    # A terceira coluna começa a menos de um espaço do fim da segunda.
    glued = [(x + stringWidth(t, "Helvetica", 11) + 0.8, top, "Rui") for x, top, t in marks if x == 160]

    [table] = tables(drawn(*marks, *glued, bold=(100,)))

    assert Doubt.COLUMNS in table.doubts


def test_a_continuation_that_starts_in_the_middle_of_a_row_is_marked() -> None:
    first = columns(
        ("Item", "Prazo", "Quem"),
        ("Portao", "2 dias", "Rui"),
        ("Bomba", "3 dias", "a empresa"),
        xs=THREE,
        top=600,
    )
    second = columns(("Item", "Prazo", "Quem"), ("", "", "contratada"), ("Muro", "1 dia", "Eva"), xs=THREE)

    [table] = tables(drawn_pages((first, (600,)), (second, (100,))))

    assert table.doubts == (Doubt.ROWS, Doubt.CONTINUATION)


def test_a_paragraph_between_two_tables_separates_them() -> None:
    document = read(grid(PRICES, [120, 60, 80, 90]), text(LONG), grid(SERVICES, [150, 120, 130]))

    assert [table.rows for table in tables(document)] == [as_rows(PRICES), as_rows(SERVICES)]


def letterhead(canvas: Canvas) -> None:
    canvas.setFont("Helvetica", 9)
    canvas.drawString(80, HEIGHT - 40, "Edificio Exemplo")
    canvas.drawString(80, 30, "Rua Modelo, 100")


MANY = [
    ["Casa", "Situacao do pagamento", "Valor"],
    *[
        [f"Casa {n}", "Em dia" if n % 3 else "Acordo em parcelas mensais ate o fim do ano", f"{n * 13},00"]
        for n in range(1, 71)
    ],
]


@pytest.mark.parametrize("borders", [True, False])
@pytest.mark.parametrize("paper", [None, letterhead])
def test_a_table_that_continues_on_the_next_pages_is_one(
    borders: bool, paper: Callable[[Canvas], None] | None
) -> None:
    document = read(text(LONG), grid(MANY, [90, 130, 80], borders=borders), text("Fim."), header=paper)

    [table] = tables(document)
    assert (table.rows, table.doubts) == (as_rows(MANY), ())
    assert document.skipped == ()
    assert set(table.row_pages) == {1, 2, 3}
    for row, page in zip(table.rows[1:], table.row_pages[1:], strict=True):
        assert f"\n{row[0]} " in document.pages[page - 1].text
    assert_no_word_is_lost(document)


@pytest.mark.parametrize("borders", [True, False])
def test_a_page_with_only_the_rest_of_a_table_is_not_skipped(borders: bool) -> None:
    document = read(grid(MANY, [90, 130, 80], borders=borders))

    assert len(document.pages) == 3
    assert SkipReason.NO_TEXT not in {skipped.reason for skipped in document.skipped}


@pytest.mark.parametrize("borders", [True, False])
def test_a_continuation_without_the_header_is_marked(borders: bool) -> None:
    document = read(grid(MANY, [90, 130, 80], borders=borders, repeat=0))

    assert any(Doubt.CONTINUATION in table.doubts for table in tables(document))
    assert_no_word_is_lost(document)


@pytest.mark.parametrize("borders", [True, False])
def test_equal_headers_on_pages_with_room_left_are_marked(borders: bool) -> None:
    first, second = PRICES[:3], [PRICES[0], *PRICES[2:]]
    widths = [120.0, 60.0, 80.0, 90.0]
    document = read(grid(first, widths, borders=borders), PageBreak(), grid(second, widths, borders=borders))

    assert [table.rows for table in tables(document)] == [as_rows(first), as_rows(second)]
    assert all(table.doubts == (Doubt.CONTINUATION,) for table in tables(document))


def test_another_table_on_the_next_page_stays_apart() -> None:
    other = [["Vaga", "Bloco", "Dono"], ["1", "A", "Joana"], ["2", "B", "Joao"], ["3", "B", "Rui"]]
    document = read(text(LONG), grid(MANY[:40], [90, 130, 80]), PageBreak(), grid(other, [90, 130, 80]))

    assert [table.rows[0] for table in tables(document)] == [tuple(MANY[0]), tuple(other[0])]
    assert tables(document)[-1].rows == as_rows(other)


DOUBTFUL: dict[str, tuple[Doubt, list[Mark], tuple[float, ...]]] = {
    "header with a missing cell": (
        Doubt.HEADER,
        columns(("Item", "Prazo", ""), ("Portao", "2 dias", "Rui"), ("Bomba", "3 dias", "Ana"), xs=THREE),
        (100,),
    ),
    "no header": (
        Doubt.HEADER,
        columns(("Portao", "2 dias", "Rui"), ("Bomba", "3 dias", "Ana"), ("Muro", "4 dias", "Eva"), xs=THREE),
        (),
    ),
    "wrapped cell with the spacing of the rows": (
        Doubt.ROWS,
        columns(
            ("Item", "Prazo", "Quem"),
            ("Portao da garagem", "2 dias", "Rui"),
            ("principal", "", ""),
            ("Bomba", "3 dias", "Ana"),
            xs=THREE,
            step=13,
        ),
        (100,),
    ),
    "row that crosses the columns": (
        Doubt.LIMITS,
        [
            *columns(
                ("Item", "Prazo", "Quem"), ("Portao", "2 dias", "Rui"), ("Muro", "1 dia", "Eva"), xs=THREE
            ),
            (70, 172, "Bomba do subsolo com troca de todas as pecas gastas"),
        ],
        (100,),
    ),
    "two columns under one title": (
        Doubt.COLUMNS,
        [
            (70, 100, "Item"),
            (200, 100, "Valores previstos no ano"),
            *columns(("Agua", "100", "200"), ("Luz", "300", "400"), xs=(70, 200, 290), top=124),
        ],
        (100,),
    ),
}


@pytest.mark.parametrize("case", DOUBTFUL)
def test_an_uncertain_reading_is_marked_and_keeps_the_original_text(case: str) -> None:
    doubt, marks, bold = DOUBTFUL[case]

    document = drawn(*marks, bold=bold)

    [table] = tables(document)
    assert doubt in table.doubts
    assert table.source_text
    assert_no_word_is_lost(document)


def test_cells_centered_in_the_row_height_are_marked() -> None:
    document = read(grid(SERVICES, [110, 90, 100], valign="MIDDLE"))

    assert tables(document)
    assert all(Doubt.ROWS in table.doubts for table in tables(document))
    assert_no_word_is_lost(document)


def test_merged_cells_in_a_bordered_table_are_marked() -> None:
    merged = Table(
        [["Item", "Valor", "Obs"], ["Agua", "", "10"], ["Luz", "20", "ok"]], colWidths=[90, 90, 90]
    )
    merged.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("SPAN", (0, 1), (1, 1))]))

    [table] = tables(read(merged))

    assert table.doubts == (Doubt.MERGED_CELLS,)


PROSE = [
    ("O condominio abre as", "O visitante informa o"),
    ("portas da piscina as", "nome na portaria e"),
    ("oito horas e fecha as", "espera a autorizacao"),
    ("vinte horas de todos", "do morador que vai"),
    ("os dias da semana.", "receber a visita."),
]
NOT_TABLES: dict[str, tuple[list[Mark], tuple[float, ...]]] = {
    "bullets": (
        columns(*[("\u2022", f"Item {w} da lista") for w in ("um", "dois", "tres")], xs=(70, 90)),
        (),
    ),
    "lettered list": (columns(("a)", "chaves"), ("b)", "crachas"), ("c)", "controles"), xs=(70, 100)), ()),
    "numbered items": (columns(("2.1.", "Avisar"), ("2.2.", "Pagar"), ("2.3.", "Sair"), xs=(70, 110)), ()),
    "signatures with a line": (
        columns(
            ("_" * 20, "_" * 20),
            ("Joana Prates", "Joao Silva"),
            ("Presidente", "Secretario"),
            xs=(70, 300),
            step=14,
        ),
        (),
    ),
    "signatures without a line": (
        columns(
            ("Joana Prates", "Joao Silva"), ("Casa 10", "Casa 12"), ("Doc 1", "Doc 2"), xs=(70, 300), step=14
        ),
        (),
    ),
    "bold names above the roles": (
        columns(
            ("Joana Prates", "Joao Silva"), ("Presidente", "Sindico"), ("Casa 1", "Casa 2"), xs=(70, 300)
        ),
        (100,),
    ),
    "text in two columns": (columns(*PROSE, xs=(70, 300), step=14), ()),
    "text in two columns with titles": (
        columns(("Piscina", "Visitas"), *PROSE, xs=(70, 300), step=14),
        (100,),
    ),
    "aligned values": (columns(("Agua", "100,00"), ("Luz", "90,00"), ("Gas", "80,00"), xs=(70, 300)), ()),
    "labels and values": (
        columns(("Nome:", "Joana"), ("Casa:", "10"), ("Data:", "5 de maio"), xs=(70, 130)),
        (),
    ),
    "summary with the page next to the dots": (
        columns(*[(f"{n}.", "Assunto", "." * 60 + str(n + 2)) for n in range(1, 5)], xs=(70, 100, 200)),
        (),
    ),
    "summary with dots": (
        columns(
            *[(f"{n}. Assunto", "." * 60, str(n + 2)) for n in range(1, 5)],
            xs=(70, 150, 400),
        ),
        (),
    ),
}


@pytest.mark.parametrize("case", NOT_TABLES)
def test_text_that_looks_like_a_table_stays_as_text(case: str) -> None:
    marks, bold = NOT_TABLES[case]

    document = drawn((70, 60, "Texto de abertura."), *marks, (70, 400, "Texto final."), bold=bold)

    assert tables(document) == []
    assert_no_word_is_lost(document)


def test_justified_text_is_not_a_table() -> None:
    style = ParagraphStyle("justified", fontSize=11, leading=15, alignment=4, spaceAfter=8)
    document = read(*[Paragraph(f"{LONG} " * 6, style) for _ in range(8)])

    assert tables(document) == []


def test_a_table_keeps_the_article_around_it() -> None:
    document = read(
        text("Art. 5 Os precos seguem a tabela."), grid(PRICES, [120, 60, 80, 90]), text("Vale hoje.")
    )

    assert [block.article for block in document.blocks] == ["Art. 5"] * 3


def test_a_table_of_many_pages_is_read_in_one_pass() -> None:
    rows = [["Casa", "Dono", "Valor"], *[[f"Casa {n}", "Rui", f"{n},00"] for n in range(1, 600)]]
    [table] = tables(read(grid(rows, [100, 100, 100])))

    assert (table.rows, table.doubts) == (as_rows(rows), ())


def test_a_two_column_table_under_a_header_centered_in_height_is_marked() -> None:
    rows = [["Vagas do predio", "Situacao"], ["10", "livre"], ["11", "ocupada"], ["12", "em obra"]]
    table = grid(rows, [60, 120], valign="MIDDLE")
    document = read(text("Texto de abertura."), table, text("Texto final."))

    assert [found.rows[-3:] for found in tables(document)] == [as_rows(rows[1:])]
    assert tables(document)[0].doubts
    assert_no_word_is_lost(document)


@pytest.mark.parametrize("bold", [(100.0,), ()])
def test_rows_as_close_as_the_header_do_not_join_above_a_distant_total(bold: tuple[float, ...]) -> None:
    rows = [
        ("Unidade", "Artigo", "Uso"),
        ("Casa 22", "Art. 5", "ocupada"),
        ("Apto 10", "Art. 5", "em atraso"),
        ("Apto 10", "Art. 12", "pendente"),
        ("Vaga 12", "Art. 9", "em atraso"),
    ]
    total = ("Total", "", "60,00")
    marks = [*columns(*rows, xs=THREE, step=16), *columns(total, xs=THREE, top=192)]

    [table] = tables(drawn(*marks, bold=bold))

    assert table.rows == (*rows, total)


def test_a_line_that_goes_on_in_lowercase_in_the_first_column_is_marked() -> None:
    rows = [
        ("Local", "Casa", "Regra"),
        ("Garagem do", "", "Vaga de"),
        ("subsolo e rampa", "Casa 34", "visita"),
    ]
    marks = [*columns(rows[0], xs=THREE), *columns(*rows[1:], xs=THREE, top=130, step=14)]

    [table] = tables(drawn(*marks, bold=(100,)))

    assert Doubt.ROWS in table.doubts


@pytest.mark.parametrize("distance", [16, 20])
def test_a_paragraph_that_fits_the_columns_below_the_last_row_is_marked(distance: float) -> None:
    rows = [("Local", "Valor"), ("Piscina", "10,00"), ("Quadra", "20,00"), ("Salao", "30,00")]
    start = 70 + stringWidth("Servico ", "Helvetica", 11)
    paragraph = (70, 160 + distance, "Servico de bomba e piscina para todas as casas do predio, sem multa.")
    marks = [*columns(*rows, xs=(70, start), step=20), paragraph]

    document = drawn(*marks, bold=(100,))

    assert all(table.rows == tuple(rows) or table.doubts for table in tables(document))
    assert_no_word_is_lost(document)


def test_a_line_all_in_lowercase_under_a_shorter_one_is_marked() -> None:
    rows = [
        ("Vaga", "Regra"),
        ("Portao", "Uso"),
        ("da garagem coberta", "so de moradores"),
        ("Rampa", "Livre"),
    ]
    marks = [*columns(rows[0], xs=(70, 200)), *columns(*rows[1:], xs=(70, 200), top=126, step=13)]

    [table] = tables(drawn(*marks, bold=(100,)))

    assert Doubt.ROWS in table.doubts


def test_a_currency_sign_left_in_the_wrong_column_is_marked() -> None:
    rows = [("Item", "Orcado hoje", "Pago"), ("Bomba", "10,00 R$", "20,00"), ("Muro", "30,00 R$", "40,00")]

    [table] = tables(drawn(*columns(*rows, xs=THREE), bold=(100,)))

    assert Doubt.COLUMNS in table.doubts


def test_a_header_line_repeated_on_every_page_is_not_lost_in_silence() -> None:
    header = ["Casa", "Taxa combinada", "Dono"]
    rows = [header, *[[f"Casa {n}", f"{n},00", "Rui"] for n in range(1, 90)]]
    [table] = tables(read(grid(rows, [100, 70, 100], bold=None, valign="BOTTOM", padding=6)))

    assert table.rows == as_rows(rows) or table.doubts


def test_lines_that_may_all_be_the_same_row_are_marked() -> None:
    first = ("Barulho depois das dez da noite no salao", "Procurar o dono e pedir a retirada")
    second = ("Avisar a administradora por escrito", "Portao da garagem que nao fecha")
    marks = [
        *columns(("Problema", "Providencia"), xs=(70, 300)),
        *columns(first, second, xs=(70, 300), top=118, step=13),
    ]

    [table] = tables(drawn(*marks, bold=(100,)))

    assert Doubt.ROWS in table.doubts


PHRASES: Rows = [
    ["Situacao", "O que fazer", "Quem avisar"],
    [
        "Vazamento de agua dentro do apartamento",
        "Fechar o registro e avisar o zelador",
        "Zelador do bloco ou o porteiro do dia",
    ],
    [
        "Falta de luz nas areas comuns do predio",
        "Ligar para a empresa de energia eletrica",
        "Administradora e a portaria do predio",
    ],
    [
        "Elevador parado entre os andares do bloco",
        "Apertar o botao e esperar pelo tecnico",
        "Empresa de manutencao ou o zelador",
    ],
]


@pytest.mark.parametrize("bold", ["Helvetica-Bold", None])
@pytest.mark.parametrize("width", [125, 140, 150])
@pytest.mark.parametrize("padding", [3, 6, 10])
@pytest.mark.parametrize("count", [2, 3])
def test_phrases_that_break_in_every_cell_stay_in_their_rows(
    count: int, padding: float, width: float, bold: str | None
) -> None:
    rows = [row[:count] for row in PHRASES]
    table = grid(rows, [width] * count, bold=bold, padding=padding)
    document = read(text("Texto de abertura."), table, text("Texto final."))

    if bold or count == 3:
        assert [found.rows for found in tables(document)] == [as_rows(rows)]
    else:
        assert tables(document) == []
        assert [found.reason for found in document.refused_tables] == [NotTable.NO_HEADER]
    assert_no_word_is_lost(document)


@pytest.mark.parametrize("width", [140, 150])
def test_a_single_row_of_long_phrases_is_kept_and_marked(width: float) -> None:
    rows = [["Direitos", "Deveres"], [LONG, LONG.replace("O morador avisa", "O sindico informa")]]
    document = read(text("Texto de abertura."), grid(rows, [width, width], padding=6), text("Texto final."))

    [table] = tables(document)

    assert table.rows == as_rows(rows)
    assert Doubt.ROWS in table.doubts


DOTS = "." * 10
DOTTED: dict[str, Rows] = {
    "empty cell": [
        ["Conta", "Obs", "Valor"],
        ["Agua", DOTS, "10,00"],
        ["Luz", DOTS, "20,00"],
        ["Gas", "Paga", "30,00"],
    ],
    "empty cell in four columns": [
        ["Conta", "Obs", "Mes", "Valor"],
        ["Agua", DOTS, "Maio", "10,00"],
        ["Luz", DOTS, "Maio", "20,00"],
        ["Gas", "Paga", "Maio", "30,00"],
    ],
    "long ellipsis": [
        ["Conta", "Motivo", "Valor"],
        ["Jan", "Conforme ata......", "10,00"],
        ["Fev", "Conforme ata......", "20,00"],
        ["Mar", "Acordo", "30,00"],
    ],
    "accounts": [
        ["Conta", "Valor"],
        *[[f"{name} ........", f"R$ {n}00,00"] for n, name in enumerate(("Agua", "Luz", "Gas"), 1)],
    ],
    "whole numbers": [
        ["Item", "Obs", "Vagas"],
        ["Hall", DOTS, "3"],
        ["Muro", DOTS, "5"],
        ["Teto", DOTS, "8"],
    ],
}


@pytest.mark.parametrize("bold", ["Helvetica-Bold", None])
@pytest.mark.parametrize("case", DOTTED)
def test_dots_do_not_hide_a_table(case: str, bold: str | None) -> None:
    rows = DOTTED[case]
    table = grid(rows, [120] * len(rows[0]), bold=bold)
    document = read(text("Texto de abertura."), table, text("Texto final."))

    if bold or (len(rows[0]) > 2 and case != "whole numbers"):
        assert [found.rows for found in tables(document)] == [as_rows(rows)]
    else:
        assert tables(document) == []
        assert document.refused_tables


@pytest.mark.parametrize("bold", ["Helvetica-Bold", None])
@pytest.mark.parametrize("widths", [(87, 78), (87, 84), (91, 78), (91, 84)])
@pytest.mark.parametrize("count", [2, 3])
def test_a_word_repeated_at_the_start_of_a_line_does_not_split_the_rows(
    count: int, widths: tuple[float, float], bold: str | None
) -> None:
    full = [
        ["Situacao", "Quem avisar", "Prazo"],
        ["Vazamento de agua no bloco", "Portaria ou Portaria virtual", "na hora"],
        ["Elevador parado com gente", "Empresa de manutencao", "na hora"],
        ["Barulho depois das dez", "Zelador do bloco", "no dia"],
    ]
    rows = [row[:count] for row in full]
    table = grid(rows, [*widths, 70][:count], bold=bold, padding=6)
    document = read(text("Texto de abertura."), table, text("Texto final."))

    if bold or count == 3:
        assert [found.rows for found in tables(document)] == [as_rows(rows)]
    else:
        assert tables(document) == []
        assert document.refused_tables


@pytest.mark.parametrize("bold", ["Helvetica-Bold", None])
@pytest.mark.parametrize("width", range(52, 66, 2))
@pytest.mark.parametrize("count", [2, 3])
def test_a_word_wider_than_the_column_is_never_split_in_silence(
    count: int, width: float, bold: str | None
) -> None:
    full = [
        ["Quem", "Situacao", "Prazo"],
        ["Empresa de manutencao", "Elevador parado com gente", "na hora"],
        ["Zelador", "Barulho", "no dia"],
        ["Administradora", "Vazamento de agua no bloco", "na hora"],
    ]
    rows = [row[:count] for row in full]
    table = grid(rows, [width, 100, 70][:count], bold=bold, padding=6)
    document = read(text("Texto de abertura."), table, text("Texto final."))

    found = tables(document)
    assert found or (not bold and document.refused_tables)
    assert all(table.rows == as_rows(rows) or table.doubts for table in found)


# Coluna estreita demais para a palavra, a data ou o código da segunda coluna.
SPLIT: dict[str, tuple[float, Rows]] = {
    "header": (64, [["Servico", "Responsavel"], ["Limpeza", "Rui"], ["Poda", "Ana"], ["Obra", "Eva"]]),
    "date": (60, [["Servico", "Dia"], ["Limpeza", "10/03/2025"], ["Poda", "11/04/2025"], ["Obra", "Hoje"]]),
    "company code": (
        80,
        [["Servico", "Codigo"], ["Limpeza", "12.345.678/0001-90"], ["Poda", "Nenhum"], ["Obra", "Nenhum"]],
    ),
    "amount": (60, [["Servico", "Valor"], ["Limpeza", "1.234.567,89"], ["Poda", "10,00"], ["Obra", "20,00"]]),
    "phone": (64, [["Servico", "Contato"], ["Limpeza", "(11)90000-0000"], ["Poda", "Rui"], ["Obra", "Ana"]]),
    "policy": (
        64,
        [["Servico", "Apolice"], ["Limpeza", "AP12B34C56D78"], ["Poda", "Nenhuma"], ["Obra", "Outra"]],
    ),
}


def split_rows(case: str, count: int) -> tuple[list[float], Rows]:
    width, rows = SPLIT[case]
    return [100, width, 80][:count], [
        [*row, "Mes" if at == 0 else "Maio"][:count] for at, row in enumerate(rows)
    ]


@pytest.mark.parametrize("padding", [1, 3, 6])
@pytest.mark.parametrize("bold", ["Helvetica-Bold", None])
@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("case", SPLIT)
def test_a_word_or_code_split_at_the_edge_is_marked(
    case: str, count: int, bold: str | None, padding: float
) -> None:
    widths, rows = split_rows(case, count)
    document = read(text("Texto de abertura."), grid(rows, widths, bold=bold, padding=padding), text("Fim."))

    found = tables(document)
    assert found or (count == 2 and not bold and document.refused_tables)
    assert any(Doubt.ROWS in table.doubts for table in found) or not found
    assert_no_word_is_lost(document)


@pytest.mark.parametrize("in_header", [True, False])
@pytest.mark.parametrize(
    "code",
    [
        "contato@example.com.br",
        "www.example.com/ata",
        "100.000,00%",
        "AP123456BCD",
        "apolice123456",
        "Pre-Aprovado-Hoje",
        "Sindico_Zelador",
        "Sindico/Zelador",
    ],
)
def test_a_code_is_marked_wherever_the_column_splits_it(code: str, in_header: bool) -> None:
    font = "Helvetica-Bold" if in_header else "Helvetica"
    rows = [["Servico", "Dia", "Mes"], ["Limpeza", "Rui", "Maio"], ["Poda", "Ana", "Maio"]]
    rows[0 if in_header else 1][1] = code
    silent: list[str] = []
    for end in range(4, len(code)):
        # Cabem as primeiras letras, e a seguinte não: o texto quebra neste ponto.
        width = stringWidth(code[:end], font, 10) + 12.1
        [table] = tables(read(grid(rows, [100, width, 80]), text("Fim.")))
        assert table.rows != as_rows(rows)
        if Doubt.ROWS not in table.doubts:
            silent.append(f"{code[:end]} {code[end:]}")

    assert silent == []


@pytest.mark.parametrize("bold", ["Helvetica-Bold", None])
@pytest.mark.parametrize("case", SPLIT)
def test_a_split_on_the_next_page_is_marked(case: str, bold: str | None) -> None:
    widths, rows = split_rows(case, 3)
    whole = [["Limpeza", "Rui", "Maio"] for _ in range(60)]
    found = tables(read(grid([rows[0], *whole, *rows[1:]], widths, bold=bold)))

    assert {page for table in found for page in table.row_pages} == {1, 2}
    assert any(Doubt.ROWS in table.doubts for table in found)


@pytest.mark.parametrize("count", [2, 3])
def test_a_split_before_a_wide_letter_is_marked(count: int) -> None:
    # O "m" é bem mais largo que a média das letras de "mbinado".
    rows = [
        ["Servico", "Prazo combinado", "Mes"],
        ["Limpeza", "Rui", "Maio"],
        ["Poda", "Portaria do", "Maio"],
    ]
    widths: list[float] = [100, 61, 80]
    [table] = tables(read(grid([row[:count] for row in rows], widths[:count])))

    assert table.rows[0][1] == "Prazo co mbinado"
    assert Doubt.ROWS in table.doubts


def test_a_header_that_is_the_widest_text_of_its_column_keeps_the_doubt() -> None:
    # Sem texto mais largo na coluna, "Valor | total" e "Responsa | vel" têm o mesmo desenho.
    rows = [["Servico", "Valor total"], ["Limpeza", "10"], ["Poda", "20"], ["Obra", "30"]]
    [table] = tables(read(grid(rows, [100, 50], bold="Helvetica-Bold")))

    assert (table.rows, table.doubts) == (as_rows(rows), (Doubt.ROWS,))


WHOLE: dict[str, tuple[float, Rows]] = {
    "words": (
        90,
        [["Servico", "Quem"], ["Limpeza", "Empresa de limpeza do bloco"], ["Poda", "Jardineiro do predio"]],
    ),
    "header of two words": (70, [["Servico", "Prazo combinado"], ["Limpeza", "10 dias"], ["Poda", "5 dias"]]),
    "numbers in words": (
        90,
        [["Servico", "Prazo"], ["Limpeza", "10 dias depois do dia 20 de maio"], ["Poda", "5 dias corridos"]],
    ),
    "signs between words": (
        100,
        [
            ["Servico", "Aviso"],
            ["Limpeza", "Visita marcada. Depois, ligar (sempre) - Bloco B"],
            ["Poda", "Sindico / Zelador do predio"],
        ],
    ),
    "whole numbers": (66, [["Servico", "Valor"], *[["Poda", f"{n}00.000,00"] for n in range(1, 7)]]),
    "whole dates": (68, [["Servico", "Dia"], *[["Poda", f"1{n}/03/2025"] for n in range(1, 7)]]),
}


@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("padding", [1, 3, 6])
@pytest.mark.parametrize("case", WHOLE)
def test_a_whole_word_or_number_is_not_marked_as_split(case: str, padding: float, count: int) -> None:
    width, rows = WHOLE[case]
    rows = [[*row, "Mes" if at == 0 else "Maio"][:count] for at, row in enumerate(rows)]

    [table] = tables(read(grid(rows, [100, width, 80][:count], padding=padding), text("Fim.")))

    assert (table.rows, table.doubts) == (as_rows(rows), ())


REFUSED = {
    "text in two columns": NotTable.PROSE,
    "text in two columns with titles": NotTable.PROSE,
    "summary with dots": NotTable.SUMMARY,
    "bullets": NotTable.LIST,
    "bold names above the roles": NotTable.SIGNATURES,
    "aligned values": NotTable.NO_HEADER,
}


@pytest.mark.parametrize("case", REFUSED)
def test_columns_refused_as_a_table_are_recorded_with_the_reason(case: str) -> None:
    marks, bold = NOT_TABLES[case]
    moved = tuple(marks), bold

    document = drawn_pages(([(70, 60, "Texto de abertura.")], ()), (list(moved[0]), moved[1]))

    assert document.refused_tables == (RefusedTable(2, REFUSED[case]),)
    assert tables(document) == []


def test_labels_and_values_are_not_reported() -> None:
    document = drawn(*NOT_TABLES["labels and values"][0])

    assert document.refused_tables == ()


VALUES: dict[str, list[str]] = {
    "Unidade": ["Casa 1", "Casa 22", "Apto 101", "Bloco A", "Vaga 12"],
    "Uso": ["livre", "ocupada", "em dia", "vencido", "pago"],
    "Permitido": ["sim", "nao", "Sim", "sim, com aviso"],
    "Prazo": ["imediato", "30 dias", "ate o dia 10", "nao se aplica"],
    "Autoriza": ["Sindico", "Administradora", "Conselho fiscal", "Zelador", "Locador"],
    "Observacao": ["conforme ata...", "ver anexo", "-", "com desconto de 10%, se pago ate o vencimento"],
    "Valor": ["10,00", "1.250,00", "R$ 90,00", "nao ha"],
    "Assinatura": ["____________"],
    "Obs": ["..........", "Conforme ata......", "paga"],
    "O que fazer": [
        "Portaria ou Portaria virtual, conforme o horario",
        "Fechar o registro e avisar o zelador do bloco",
        "Ligar para a empresa de energia e esperar pelo tecnico",
    ],
    "Quem avisar": [
        "Portaria ou Portaria virtual, conforme a hora",
        "Empresa de manutencao ou o zelador do bloco",
        "Sindico e conselho fiscal do condominio",
    ],
    "Situacao": [
        "Vazamento de agua dentro do apartamento",
        "Elevador parado entre os andares do bloco",
        "Falta de luz nas areas comuns de todos os predios",
    ],
}


class Draw:
    """Sorteio que se repete igual para a mesma semente."""

    def __init__(self, seed: str) -> None:
        self.numbers = iter(hashlib.shake_256(seed.encode()).digest(400))

    def choice[T](self, options: Sequence[T]) -> T:
        return options[next(self.numbers) % len(options)]

    def sample[T](self, options: Sequence[T], count: int) -> list[T]:
        left = list(options)
        return [left.pop(next(self.numbers) % len(left)) for _ in range(count)]


PHRASE_COLUMNS = ["Situacao", "O que fazer", "Quem avisar"]


def random_table(draw: Draw) -> tuple[Rows, Flowable]:
    numbers = draw.choice([None, "N.", "Item"])
    names = draw.sample(list(VALUES), draw.choice([2, 3, 4]) - bool(numbers))
    if draw.choice([True, False, False]):
        numbers, names = None, draw.sample(PHRASE_COLUMNS, draw.choice([2, 3]))
    rows = [[*filter(None, [numbers]), *names]]
    for at in range(1, draw.choice(range(2, 10))):
        rows.append([*([f"{at}."] if numbers else []), *(draw.choice(VALUES[name]) for name in names)])
    if draw.choice([True, False, False]):
        rows.append(["Total", *["" for _ in rows[0][2:]], "60,00"])
    font, bold = draw.choice([("Helvetica", "Helvetica-Bold"), ("Times-Roman", "Times-Bold")])
    size = draw.choice([8, 10, 11])
    widths = [
        min(140, max(stringWidth(row[at], bold, size) for row in rows)) + draw.choice([13, 20, 40])
        for at in range(len(rows[0]))
    ]
    # Duas colunas sem cabeçalho em negrito são também "rótulo e valor".
    has_bold = len(widths) == 2 or draw.choice([True, True, False])
    padding = draw.choice([1, 3, 6])
    return rows, grid(rows, widths, font=font, bold=bold if has_bold else None, size=size, padding=padding)


def test_random_tables_are_read_right_or_marked() -> None:
    exact = 0
    for number in range(150):
        rows, table = random_table(Draw(f"table {number}"))
        document = read(text("Texto de abertura."), table, text("Texto final."))
        found = tables(document)

        assert found, f"table {number} became text: {rows}"
        assert_no_word_is_lost(document)
        is_exact = [block.rows for block in found] == [as_rows(rows)]
        exact += is_exact
        assert is_exact or all(block.doubts for block in found), f"table {number} is wrong: {rows}"
    assert exact > 140


# Palavra, data ou código e as letras que cabem na linha: a célula corta o resto para baixo.
BORDERED_SPLITS = [
    ("Responsavel", 8),
    ("Administradora", 10),
    ("10/03/2025", 6),
    ("12.345.678/0001-90", 9),
    ("AP123456BCD", 7),
    ("contato@example.com", 11),
]


def bordered(cell: str, available: float, *, in_header: bool = False, **style: Any) -> Block:
    """Tabela com bordas em que a segunda coluna deixa `available` pontos para o texto."""
    rows = [["Servico", "Dia", "Mes"], ["Limpeza", "Rui", "Maio"], ["Poda", "Ana", "Maio"]]
    rows[0 if in_header else 1][1] = cell
    side = style.get("side", 6)
    widths: list[float] = [100, available + side + style.get("right_side", side), 80]
    document = read(grid(rows, widths, borders=True, **style), text("Fim."))
    assert_no_word_is_lost(document)
    [table] = tables(document)
    return table


@pytest.mark.parametrize("align", ["LEFT", "CENTER", "RIGHT"])
@pytest.mark.parametrize("side", [0, 2, 6])
@pytest.mark.parametrize("in_header", [True, False])
@pytest.mark.parametrize(("word", "fits"), BORDERED_SPLITS)
def test_a_split_word_in_a_bordered_table_is_marked(
    word: str, fits: int, in_header: bool, side: float, align: str
) -> None:
    font = "Helvetica-Bold" if in_header else "Helvetica"
    available = stringWidth(word[:fits], font, 10) + 0.1

    table = bordered(word, available, in_header=in_header, side=side, align=align)

    cell = table.rows[0 if in_header else 1][1]
    assert cell != word and cell.replace(" ", "") == word
    assert table.doubts == (Doubt.SPLIT_WORD,)


@pytest.mark.parametrize("word", ["Responsavel", "10/03/2025"])
def test_every_split_point_of_a_bordered_cell_is_marked(word: str) -> None:
    silent: list[str] = []
    for fits in range(1, len(word)):
        table = bordered(word, stringWidth(word[:fits], "Helvetica", 10) + 0.1)
        if table.doubts != (Doubt.SPLIT_WORD,):
            silent.append(table.rows[1][1])

    assert silent == []


SPACED = [
    "Prazo combinado",
    "Empresa de limpeza do bloco",
    "Visita marcada para o dia 20 de maio",
    "Sindico / Zelador do predio",
]


@pytest.mark.parametrize("align", ["LEFT", "CENTER", "RIGHT"])
@pytest.mark.parametrize("side", [0, 2, 6, 14])
def test_a_break_between_words_with_room_left_is_not_marked(side: float, align: str) -> None:
    for phrase in SPACED:
        # A maior palavra cabe com folga de mais de uma letra.
        for available in (64, 90, 200):
            table = bordered(phrase, available, side=side, align=align)

            assert (table.rows[1][1], table.doubts) == (phrase, ())


@pytest.mark.parametrize("align", ["LEFT", "CENTER", "RIGHT"])
@pytest.mark.parametrize(("side", "right_side"), [(0, 12), (12, 0), (2, 8), (8, 2)])
def test_a_split_is_marked_when_the_side_margins_differ(side: float, right_side: float, align: str) -> None:
    for word, fits in BORDERED_SPLITS:
        available = stringWidth(word[:fits], "Helvetica", 10) + 0.1

        table = bordered(word, available, side=side, right_side=right_side, align=align)

        assert table.doubts == (Doubt.SPLIT_WORD,)


def test_a_short_text_far_from_the_border_is_not_taken_as_the_margin() -> None:
    rows = [["A", "B"], ["Responsavel pela administradora", "ok"]]

    [table] = tables(read(grid(rows, [140, 90], borders=True)))

    assert (table.rows, table.doubts) == (as_rows(rows), ())


@pytest.mark.parametrize("side", [0, 6])
def test_empty_cells_and_separate_paragraphs_are_not_marked(side: float) -> None:
    style = ParagraphStyle("cell", fontSize=10, leading=12)
    paragraphs = [Paragraph(part, style) for part in ("Sala de reuniao", "bloco dos fundos")]
    cells = [["Item", "Local"], ["", paragraphs], ["Salao<br/>de festas", ""]]
    content = [
        [Paragraph(cell, style) if isinstance(cell, str) and cell else cell for cell in row] for row in cells
    ]
    bordered_grid = TableStyle(
        [("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("LEFTPADDING", (0, 0), (-1, -1), side)]
    )

    [table] = tables(read(Table(content, colWidths=[90, 130], style=bordered_grid)))

    assert table.rows == (
        ("Item", "Local"),
        ("", "Sala de reuniao bloco dos fundos"),
        ("Salao de festas", ""),
    )
    assert table.doubts == ()


@pytest.mark.parametrize("split", [True, False])
def test_merged_cells_are_measured_by_their_own_width(split: bool) -> None:
    style = ParagraphStyle("cell", fontSize=10, leading=12)
    cell = Paragraph("Responsavel pela administradora", style)
    widths = [30, 30, 80] if split else [70, 70, 80]
    merged = Table(
        [["A", "B", "Obs"], [cell, "", "ok"], ["C", "D", "ok"]],
        colWidths=widths,
        style=TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black), ("SPAN", (0, 1), (1, 1))]),
    )

    [table] = tables(read(merged))

    expected = (Doubt.MERGED_CELLS, Doubt.SPLIT_WORD) if split else (Doubt.MERGED_CELLS,)
    assert table.doubts == expected


@pytest.mark.parametrize("in_header", [True, False])
def test_a_split_on_the_next_page_of_a_bordered_table_is_marked(in_header: bool) -> None:
    rows = [["Servico", "Dia"], *[["Limpeza", "Rui"] for _ in range(60)], ["Obra", "Responsavel"]]
    if in_header:
        rows = [["Servico", "Responsavel"], *[["Limpeza", "Rui"] for _ in range(60)]]

    [table] = tables(read(grid(rows, [100, 60], borders=True)))

    assert set(table.row_pages) == {1, 2}
    assert table.doubts == (Doubt.SPLIT_WORD,)


QUEM = [["Item", "Quem", "Valor"], ["Poda", "", "1.234,56"], ["Obra", "Ana", "10,00"]]


def quem(word: str, fits: int, value_side: float = 6, neighbor: str = "1.234,56", own: str = "Ana") -> Block:
    """Tabela em que só `word` não cabe na coluna do meio; as vizinhas têm margem e texto próprios."""
    rows = [list(row) for row in QUEM]
    rows[1][1], rows[1][2], rows[2][1] = word, neighbor, own
    width = stringWidth(word[:fits], "Helvetica", 10) + 12.1
    value_width = stringWidth("1.234,56", "Helvetica", 10) + 2 * value_side + 0.1
    style = TableStyle(
        [
            ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
            ("LEFTPADDING", (2, 0), (2, -1), value_side),
            ("RIGHTPADDING", (2, 0), (2, -1), value_side),
        ]
    )
    cell = ParagraphStyle("cell", fontSize=10, leading=12)
    # O texto simples não quebra: invade a margem ou passa da borda.
    content = [[Paragraph(text, cell) if at == 1 else text for at, text in enumerate(row)] for row in rows]
    [table] = tables(read(Table(content, colWidths=[60, width, value_width], style=style)))
    return table


@pytest.mark.parametrize("value_side", [0, 1, 2, 3, 6])
def test_the_margin_of_another_column_does_not_hide_a_split(value_side: float) -> None:
    for word, fits in BORDERED_SPLITS:
        table = quem(word, fits, value_side)

        assert table.doubts == (Doubt.SPLIT_WORD,), table.rows[1][1]


@pytest.mark.parametrize("where", ["neighbor", "own"])
@pytest.mark.parametrize("overflow", ["9.999,0000000", "texto grande demais"])
def test_text_that_runs_over_a_border_does_not_hide_a_split(overflow: str, where: str) -> None:
    for word, fits in BORDERED_SPLITS:
        texts = {"neighbor": "1.234,56", "own": "Ana", where: overflow}

        table = quem(word, fits, neighbor=texts["neighbor"], own=texts["own"])

        assert Doubt.SPLIT_WORD in table.doubts, table.rows[1][1]


@pytest.mark.parametrize("lines", [1, 3])
@pytest.mark.parametrize("align", ["LEFT", "CENTER", "RIGHT"])
def test_a_natural_break_with_room_is_not_marked_in_a_table_aligned_alike(align: str, lines: int) -> None:
    header = ["Servico", "Responsavel", "Prazo"]
    cell = "Administradora contratada"
    for room in (10, 16, 21, 30):
        rows = [header, ["Limpeza", cell, "10 dias"], ["Poda", "Rui", "5 dias"], ["Obra", "Ana", "1 dia"]]
        width = stringWidth("Administradora", "Helvetica", 10) + 12 + room
        table = grid(rows[: lines + 1], [90, width, 70], borders=True, align=align, first_align=align)

        [found] = tables(read(table))

        assert (found.rows, found.doubts) == (as_rows(rows[: lines + 1]), ()), room


@pytest.mark.parametrize("align", ["LEFT", "CENTER", "RIGHT"])
@pytest.mark.parametrize("side", [0, 3, 6])
def test_the_mark_goes_away_once_the_room_passes_the_limit(side: float, align: str) -> None:
    # A palavra seguinte começa em "c"; a letra estimada é a maior entre ela e a média da palavra.
    letter = max(
        stringWidth("c", "Helvetica", 10), stringWidth("contratada", "Helvetica", 10) / len("contratada")
    )
    limit = letter + 2 * (6 - side)
    for room, expected in ((limit - 0.5, (Doubt.SPLIT_WORD,)), (limit + 0.5, ())):
        width = stringWidth("Administradora", "Helvetica", 10) + 2 * side + room
        rows = [["Servico", "Quem"], ["Limpeza", "Administradora contratada"]]

        [table] = tables(read(grid(rows, [90, width], borders=True, side=side, align=align)))

        assert (table.rows, table.doubts) == (as_rows(rows), expected)


@pytest.mark.parametrize("align", ["LEFT", "RIGHT"])
@pytest.mark.parametrize("side", [8, 10, 14])
def test_a_split_is_marked_in_a_table_with_wide_margins(side: float, align: str) -> None:
    for word, fits in BORDERED_SPLITS:
        available = stringWidth(word[:fits], "Helvetica", 10) + 0.1

        table = bordered(word, available, side=side, align=align)

        assert table.rows[1][1] != word
        assert table.doubts == (Doubt.SPLIT_WORD,), table.rows[1][1]


@pytest.mark.parametrize(
    "style",
    [
        {"firstLineIndent": 14},
        {"leftIndent": 10},
        {"leftIndent": 12, "bulletIndent": 0, "bulletText": "-"},
    ],
    ids=["first line indent", "indented paragraph", "list"],
)
def test_an_indented_cell_with_room_left_is_not_marked(style: dict[str, Any]) -> None:
    cell = ParagraphStyle(
        "cell", fontSize=10, leading=12, **{k: v for k, v in style.items() if k != "bulletText"}
    )
    item = Paragraph("Administradora contratada", cell, bulletText=style.get("bulletText"))
    indent = style.get("leftIndent", style.get("firstLineIndent", 0))
    width = stringWidth("Administradora", "Helvetica", 10) + 12 + indent + 20
    bordered_grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)])
    content = [["Servico", "Quem"], ["Limpeza", item]]

    [table] = tables(read(Table(content, colWidths=[90, width], style=bordered_grid)))

    assert table.rows[1][1].endswith("Administradora contratada")
    assert table.doubts == ()


# Palavras de larguras quase iguais: centralizadas, parecem alinhadas dos dois lados.
EVEN_LINES = ["próximas semanas", "veículo elétrico", "multa diária"]


@pytest.mark.parametrize("phrase", EVEN_LINES)
def test_centered_lines_of_the_same_width_do_not_widen_the_margin(phrase: str) -> None:
    for room in (8, 12, 16, 20):
        width = stringWidth(phrase.split()[0], "Helvetica", 10) + 12 + room
        rows = [["Servico", "Dia"], ["Limpeza", phrase]]

        [table] = tables(read(grid(rows, [90, width], borders=True, align="CENTER")))

        assert (table.rows, table.doubts) == (as_rows(rows), ()), room
