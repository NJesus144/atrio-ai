from collections import Counter
from collections.abc import Callable, Sequence
from time import process_time

import pytest
from test_ingestion import HEIGHT, both, lines, make_pdf, table

from atrio_worker.ingestion import Block, Document, DocumentSource, Page, read_pdf, split_document
from atrio_worker.ingestion.masking import MaskedDocument, mask_document
from atrio_worker.privacy import mask_personal_data

FORMATTED = [
    "123.456.789-00",
    "123456789-00",
    "(11) 98888-7777",
    "11 98888-7777",
    "+55 11 98888-7777",
    "(11) 3333-4444",
    "ana.lima@example.com",
    "ana-lima@sub-dominio.example.com",
]
Split = Callable[[str, str], Document]


def text(value: str, page: int = 1, repeated: bool = False, breaks: tuple[int, ...] = ()) -> Block:
    return Block("text", value, page, 0, repeated=repeated, breaks=breaks)


def grid(rows: Sequence[Sequence[str]], page: int = 1, source_text: str | None = None) -> Block:
    cells = tuple(tuple(row) for row in rows)
    source = "\n".join(" ".join(row) for row in rows) if source_text is None else source_text
    joined = "\n".join(" | ".join(row) for row in rows)
    return Block("table", joined, page, 0, rows=cells, row_pages=(page,) * len(rows), source_text=source)


def document(*blocks: Block) -> Document:
    numbers = sorted({page for block in blocks for page in (block.page, *block.row_pages)})
    return Document("hash", tuple(Page(number, "bruto") for number in numbers), blocks, ())


def stored(masked: MaskedDocument) -> str:
    """Tudo o que fica guardado, já com os trechos."""
    found = masked.document
    split = split_document(found, DocumentSource("doc", "predio", "ata", "Ata"), 2000)
    return "\n".join(
        [
            *(page.text for page in found.pages),
            *(value for b in found.blocks for value in (b.text, b.source_text, *sum(b.rows, ()))),
            *(value for c in split.chunks for value in (c.text, c.search_text, *c.section, *c.table_sources)),
        ]
    )


SPLITS: dict[str, Split] = {
    "lines": lambda a, b: document(text(f"Ana: {a} {b} hoje", breaks=(len(f"Ana: {a}"),))),
    "blocks": lambda a, b: document(text(f"Ana: {a}"), text(f"{b} hoje")),
    "pages": lambda a, b: document(text(f"Ana: {a}"), text("Timbre", 2, repeated=True), text(f"{b} hoje", 2)),
    "cell": lambda a, b: document(grid([["Nome", "Contato"], ["Ana", f"{a} {b}"]])),
    "row": lambda a, b: document(grid([["Nome", "Contato", ""], ["Ana", a, b]])),
    "column": lambda a, b: document(grid([["Nome", "Contato"], ["Ana", a], ["Lima", b]])),
    "table pages": lambda a, b: document(
        grid([["Nome", "Contato"], ["Ana", a]]), grid([["Nome", "Contato"], ["Lima", b]], 2)
    ),
    "table and text": lambda a, b: document(grid([["Nome", "Contato"], ["Ana", a]]), text(f"{b} hoje", 2)),
    "text and table": lambda a, b: document(text(f"Ana: {a}"), grid([[b, "x"], ["Ana", "y"]])),
}


@pytest.mark.parametrize("where", SPLITS)
@pytest.mark.parametrize("datum", FORMATTED)
def test_masks_a_datum_split_at_any_point(where: str, datum: str) -> None:
    for at in range(1, len(datum)):
        first, second = datum[:at].strip(), datum[at:].strip()
        bare_area_code = first == "11" and second[0].isdigit()
        if where in ("column", "table pages", "table and text", "text and table") and bare_area_code:
            continue
        masked = mask_document(SPLITS[where](first, second))
        assert masked.counts.total() == 1, (first, second)
        kept = stored(masked)
        for piece in (first, second):
            assert sum(map(str.isdigit, piece)) < 4 or piece not in kept, (first, second)


@pytest.mark.parametrize("where", ["lines", "blocks", "pages", "cell"])
def test_masks_eleven_digits_split_between_lines(where: str) -> None:
    masked = mask_document(SPLITS[where]("12345", "678900"))
    assert masked.counts == Counter({"[número pessoal]": 1})
    assert "678900" not in stored(masked)


@pytest.mark.parametrize("where", SPLITS)
def test_masks_a_mobile_without_area_code_split_after_the_hyphen(where: str) -> None:
    masked = mask_document(SPLITS[where]("98888-", "7777"))
    assert masked.counts == Counter({"[telefone]": 1})
    kept = stored(masked)
    assert "98888" not in kept and "7777" not in kept


@pytest.mark.parametrize("where", ["lines", "blocks", "pages", "cell"])
def test_masks_a_mobile_without_area_code_split_before_the_hyphen(where: str) -> None:
    masked = mask_document(SPLITS[where]("98888", "-7777"))
    assert masked.counts == Counter({"[telefone]": 1})
    kept = stored(masked)
    assert "98888" not in kept and "7777" not in kept


def test_masks_a_mobile_without_area_code_split_at_any_point_when_it_fills_the_cell() -> None:
    for at in range(1, len("98888-7777")):
        rows = [["Nome", "Celular"], ["Ana", f"{'98888-7777'[:at]} {'98888-7777'[at:]}"]]
        masked = mask_document(document(grid(rows)))
        assert masked.document.blocks[0].rows[1] == ("Ana", "[telefone]"), at


@pytest.mark.parametrize("where", ["row", "column", "table pages", "table and text", "text and table"])
@pytest.mark.parametrize("area_code", ["(11)", "+55 11"])
def test_an_area_code_in_another_cell_belongs_to_the_mobile(where: str, area_code: str) -> None:
    masked = mask_document(SPLITS[where](area_code, "98888-7777"))
    assert masked.counts == Counter({"[telefone]": 1})
    kept = stored(masked)
    assert "98888" not in kept
    # Na mesma linha, um número curto ao lado pode ser o da unidade e fica.
    assert (area_code in kept) == (where == "row" and area_code == "(11)")


def test_masks_an_email_split_in_three_lines() -> None:
    masked = mask_document(document(grid([["Contato"], ["ana.lima@ex ample.c om"]])))
    assert masked.document.blocks[0].rows[1] == ("[e-mail]",)


ORDINARY = [
    grid([["Unidade", "Anterior", "Atual"], ["11", "95000", "1200"], ["12", "95120", "1310"]]),
    grid([["Mês", "Leitura"], ["1", "99875"], ["2", "100012"], ["3", "100980"]]),
    grid([["Item", "Valor"], ["Fachada", "120.000.000"], ["Telhado", "10.000"], ["Total", "12"]]),
    grid([["Consumo"], ["20"], ["3000-4000"], ["30"], ["4001-5000"]]),
    grid([["Início", "Taxa"], ["01/02/2026", "R$ 4.350,00"], ["28/02/2026", "R$ 1.980,00"]]),
    text("Apólice 0026.114.000873, CNPJ 12.345.678/0001-90, em 27/12/2026 às 10:30."),
    text("Siga @atrio.example"),
    grid([["Anterior", "Ajuste", "Atual"], ["95000", "-", "1200"], ["95120", "-1310", "9"]]),
    grid([["Saldo"], ["95000"], ["-1200"], ["-"], ["1310"]]),
    grid([["Andar", "Faixa"], ["9", "5000-6000"], ["98", "123-2026"]]),
    grid([["Item"], ["9"], ["2025-2026"], ["9"], ["3333-4444"]]),
    grid([["CEP", "Número"], ["90010-150", "3"], ["Rua A, 90010-150 3", "98765-4"], ["", "100"]]),
    text("CEP 90010-150 3 andares, item 9 2025-2026, conta 98765-4 100 reais", breaks=(13, 31, 56)),
]


def test_numbers_of_neighbour_blocks_do_not_become_a_mobile() -> None:
    values = ["CEP 90010-150", "3 blocos", "Artigo 9", "2025-2026", "Conta 98765-4", "100 reais"]
    masked = mask_document(document(*map(text, values)))
    assert masked.counts.total() == 0
    assert [block.text for block in masked.document.blocks] == values


@pytest.mark.parametrize("block", ORDINARY, ids=range(len(ORDINARY)))
def test_ordinary_numbers_do_not_change(block: Block) -> None:
    masked = mask_document(document(block))
    assert masked.counts.total() == 0
    assert masked.document.blocks[0].text == block.text
    assert masked.document.blocks[0].rows == block.rows


def test_a_number_before_the_next_item_is_not_a_split_datum() -> None:
    blocks = text("Contrato 1234567890"), text("1. Objeto"), text("Protocolo 1234567890"), text("2.1. Prazo")
    masked = mask_document(document(*blocks))
    assert [block.text for block in masked.document.blocks] == [block.text for block in blocks]


def test_a_phone_beside_a_unit_number_keeps_the_unit() -> None:
    masked = mask_document(document(grid([["Unidade", "Telefone"], ["52", "98888-7777"]])))
    assert masked.document.blocks[0].rows[1] == ("52", "[telefone]")


def test_the_layout_text_of_a_table_does_not_keep_a_datum_wrapped_in_a_cell() -> None:
    source = "Nome Contato Telefone\nAna ana.lima@ (11) 98888-\nLima example.com 7777"
    rows = [["Nome", "Contato", "Telefone"], ["Ana Lima", "ana.lima@ example.com", "(11) 98888- 7777"]]
    masked = mask_document(document(grid(rows, source_text=source)))
    assert masked.counts == Counter({"[e-mail]": 1, "[telefone]": 1})
    kept = stored(masked)
    assert "ana.lima" not in kept and "98888" not in kept and "7777" not in kept


def test_the_layout_text_of_a_table_without_personal_data_is_kept() -> None:
    source = "Item Valor\nLimpeza geral 10,00"
    masked = mask_document(
        document(grid([["Item", "Valor"], ["Limpeza geral", "10,00"]], source_text=source))
    )
    assert masked.document.blocks[0].source_text == source


def test_a_cut_email_does_not_keep_the_name_of_the_person() -> None:
    masked = mask_document(document(text("Contato: ana.lima@ (11) 98888-7777")))
    assert masked.document.blocks[0].text == "Contato: [e-mail] [telefone]"


def test_letterhead_counts_once_and_is_masked_on_every_page() -> None:
    blocks = [text("Portaria (11) 3333-4444", page, repeated=True) for page in (1, 2, 3)]
    masked = mask_document(document(*blocks, text("Aviso.", 3)))
    assert masked.counts == Counter({"[telefone]": 1})
    assert "3333" not in stored(masked)


def test_the_page_text_comes_from_the_masked_blocks() -> None:
    masked = mask_document(document(text("CPF 123.456.789-"), text("00 informado", 2)))
    assert [page.text for page in masked.document.pages] == ["CPF [CPF]", "informado"]


def test_a_pdf_with_data_split_between_lines_cells_and_pages() -> None:
    content = make_pdf(
        both(
            lines(
                "O contato da Ana é ana-",
                "lima@example.com e o CPF dela é 123456789-",
                "00, sem erro.",
                step=14,
            ),
            table([["Nome", "E-mail"], ["Ana", "ana.lima@\nexample.com"]], [80, 90], top=160),
            lines("Ligue para (11) 98888-", top=HEIGHT - 80),
        ),
        lines("7777 em caso de dúvida."),
    )
    raw = read_pdf(content)
    assert mask_personal_data("\n".join(block.text for block in raw.blocks)).count("[") < 4
    masked = mask_document(raw)
    assert masked.counts == Counter({"[e-mail]": 2, "[CPF]": 1, "[telefone]": 1})
    kept = stored(masked)
    for piece in ("lima@", "ana.lima", "123456789", "98888", "7777"):
        assert piece not in kept


def test_a_long_document_is_masked_quickly() -> None:
    line = "Fale (11) 98888-7777 ou 12345"
    breaks = tuple(at * (len(line) + 1) - 1 for at in range(1, 8000))
    start = process_time()
    mask_document(document(text(" ".join([line] * 8000), breaks=breaks)))
    assert process_time() - start < 10
