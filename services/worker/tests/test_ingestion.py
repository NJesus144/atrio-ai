import hashlib
import io
import logging
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Image as Picture
from reportlab.platypus import Table, TableStyle
from shared_reading import read_once

from atrio_worker.ingestion import Block, Document, Refusal, RefusedFile, Skipped, SkipReason, read_pdf

BUILDINGS = Path(__file__).resolve().parents[3] / "corpus" / "predios"
PDFS = sorted(BUILDINGS.glob("*/pdfs/*.pdf"))
WIDTH, HEIGHT = A4
Draw = Callable[[Canvas], None]


@pytest.fixture(scope="module")
def corpus() -> dict[Path, Document]:
    return {path: read_once(path.read_bytes()) for path in PDFS}


def make_pdf(*pages: Draw, encrypt: str | None = None) -> bytes:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4, encrypt=encrypt, invariant=1)
    for draw in pages:
        draw(canvas)
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def lines(*texts: str, top: float = 80, step: float = 30, font: str = "Helvetica") -> Draw:
    def draw(canvas: Canvas) -> None:
        canvas.setFont(font, 11)
        for index, text in enumerate(texts):
            canvas.drawString(70, HEIGHT - top - index * step, text)

    return draw


def image(canvas: Canvas) -> None:
    picture = io.BytesIO()
    Image.new("RGB", (20, 20), "gray").save(picture, "PNG")
    picture.seek(0)
    Picture(picture, 100, 100).drawOn(canvas, 100, 300)


def table(rows: list[list[str]], widths: list[float], top: float = 120) -> Draw:
    def draw(canvas: Canvas) -> None:
        drawn = Table(
            rows, colWidths=widths, style=TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)])
        )
        _, height = drawn.wrapOn(canvas, WIDTH, HEIGHT)
        drawn.drawOn(canvas, 70, HEIGHT - top - height)

    return draw


def both(*draws: Draw) -> Draw:
    def draw(canvas: Canvas) -> None:
        for each in draws:
            each(canvas)

    return draw


def refusal_of(content: bytes) -> Refusal:
    with pytest.raises(RefusedFile) as refused:
        read_pdf(content)
    return refused.value.code


def words(text: str) -> Counter[str]:
    return Counter(re.findall(r"\w+", text.lower()))


def test_every_corpus_page_has_text_and_none_is_skipped(corpus: dict[Path, Document]) -> None:
    assert len(corpus) == 50
    assert sum(len(document.pages) for document in corpus.values()) == 74
    for path, document in corpus.items():
        assert document.skipped == (), path.stem
        assert [page.number for page in document.pages] == list(range(1, len(document.pages) + 1))
        assert all(page.text.strip() for page in document.pages), path.stem
        assert {block.page for block in document.blocks} == {page.number for page in document.pages}
        assert [block.order for block in document.blocks] == list(range(len(document.blocks)))
        assert document.content_hash == hashlib.sha256(path.read_bytes()).hexdigest()


def test_every_word_of_a_page_is_in_a_block_except_the_footer(corpus: dict[Path, Document]) -> None:
    for path, document in corpus.items():
        sheet = yaml.safe_load((path.parents[1] / "ficha.yaml").read_text(encoding="utf-8"))
        for page in document.pages:
            body, _, footer = page.text.rpartition("\n")
            assert footer == f"{sheet['predio']['nome']} Página {page.number}", path.stem
            in_blocks = " ".join(block.text for block in document.blocks if block.page == page.number)
            read = Counter(word for word in in_blocks.split() if word != "|")
            assert read == Counter(body.split()), f"{path.stem} page {page.number}"


def test_blocks_keep_every_word_of_the_source_texts(corpus: dict[Path, Document]) -> None:
    for path, document in corpus.items():
        source = (path.parents[1] / "fontes" / f"{path.stem}.md").read_text(encoding="utf-8")
        source = re.sub(r"(?m)^(::(tabela|fim|espaco).*|::\w+ |#+ |- )", "", source).replace("**", "")
        assert words(" ".join(block.text for block in document.blocks)) == words(source), path.stem


def source_tables() -> dict[str, list[tuple[tuple[str, ...], ...]]]:
    found: dict[str, list[tuple[tuple[str, ...], ...]]] = {}
    for path in BUILDINGS.glob("*/fontes/*.md"):
        text = path.read_text(encoding="utf-8").replace("**", "")
        for body in re.findall(r"(?ms)^::tabela \w+ \S+\n(.*?)^::fim", text):
            rows = tuple(tuple(cell.strip() for cell in line.split("|")) for line in body.splitlines())
            found.setdefault(path.stem, []).append(rows)
    return found


def test_corpus_tables_match_the_source_cell_by_cell_and_none_is_false(corpus: dict[Path, Document]) -> None:
    expected = source_tables()
    read = {
        path.stem: [block for block in document.blocks if block.kind == "table"]
        for path, document in corpus.items()
    }
    found = [block for tables in read.values() for block in tables]
    assert sum(map(len, expected.values())) == len(found) == 15
    assert {name: [table.rows for table in tables] for name, tables in read.items() if tables} == expected
    for block in found:
        assert block.doubts == ()
        assert block.row_pages == (block.page,) * len(block.rows)
        assert words(block.source_text) == words(block.text)


def test_corpus_articles_and_items_are_identified(corpus: dict[Path, Document]) -> None:
    blocks = [block for document in corpus.values() for block in document.blocks]
    numbered = re.compile(r"(Art\.|Artigo|CLÁUSULA) \d+|\d+\.\d+\.")
    starts = [block for block in blocks if block.kind == "text" and numbered.match(block.text)]
    assert starts
    for block in starts:
        assert block.article is not None and block.text.startswith(block.article), block.text


def test_corpus_closings_and_signatures_have_no_article(corpus: dict[Path, Document]) -> None:
    signed = 0
    for path, document in corpus.items():
        source = (path.parents[1] / "fontes" / f"{path.stem}.md").read_text(encoding="utf-8")
        _, mark, closing = source.replace("**", "").rpartition("::espaco")
        if not mark:
            continue
        signed += 1
        expected = words(re.sub(r"(?m)^::\w+", "", closing.partition("\n")[2]))
        read: Counter[str] = Counter()
        for block in reversed(document.blocks):
            if read == expected:
                break
            assert block.article is None, f"{path.stem}: {block.text}"
            read += words(block.text)
        assert read == expected, path.stem
    assert signed


def test_identifies_titles_headings_and_the_body_of_each_article() -> None:
    def title(canvas: Canvas) -> None:
        canvas.setFont("Helvetica-Bold", 16)
        canvas.drawString(70, HEIGHT - 50, "REGRAS DA CASA")

    content = make_pdf(
        both(
            title,
            lines("Uso do salao", top=80, font="Helvetica-Bold"),
            lines("Art. 9º O salao fecha cedo.", "Paragrafo sem marca.", top=105, step=22),
            lines(
                "Art. 13 A entrega segue a lista:", "a) chaves;", "2.1. O prazo termina.", top=150, step=22
            ),
            lines("Outros temas", top=225, font="Helvetica-Bold"),
            lines("Texto sem numero.", top=250),
        )
    )

    read = [(block.kind, block.article) for block in read_pdf(content).blocks]

    assert read == [
        ("title", None),
        ("heading", None),
        ("text", "Art. 9º"),
        ("text", "Art. 9º"),
        ("text", "Art. 13"),
        ("text", "Art. 13"),
        ("text", "2.1"),
        ("heading", None),
        ("text", None),
    ]


def test_text_under_a_clause_heading_belongs_to_the_clause() -> None:
    content = make_pdf(
        both(
            lines("Cláusula 3 - Valor", font="Helvetica-Bold"),
            lines("O valor é mensal.", top=105),
        )
    )

    assert read_pdf(content).blocks[1].article == "Cláusula 3"


def test_an_article_keeps_its_number_on_the_next_page() -> None:
    content = make_pdf(lines("Art. 5 O morador que sair"), lines("deve avisar a portaria."))

    second = read_pdf(content).blocks[1]

    assert (second.page, second.article) == (2, "Art. 5")


def article_blocks(content: bytes) -> list[tuple[str, str | None]]:
    return [(block.kind, block.article) for block in read_pdf(content).blocks]


@pytest.mark.parametrize(
    ("heading", "article"),
    [("Art. 13 - Do silencio", "Art. 13"), ("2.1. Prazo", "2.1"), ("Art. 6 Multa de R$ 100.", "Art. 6")],
)
def test_an_article_written_in_bold_names_the_text_below(heading: str, article: str) -> None:
    content = make_pdf(
        both(
            lines("Art. 5 Regra anterior."),
            lines(heading, top=110, font="Helvetica-Bold"),
            lines("O corpo da regra.", top=135),
        )
    )

    assert article_blocks(content) == [("text", "Art. 5"), ("heading", article), ("text", article)]


def test_a_reference_at_the_top_of_a_page_does_not_start_an_article() -> None:
    content = make_pdf(
        lines("Art. 5 O morador segue o disposto no"),
        lines("Art. 9 da Lei e avisa.", "Outro aviso.", step=22),
    )

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5"] * 3


def test_a_new_article_can_start_at_the_top_of_a_page() -> None:
    content = make_pdf(lines("Art. 5 O morador avisa."), lines("Art. 6 A portaria anota."))

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5", "Art. 6"]


def stretched(text: str, width: float) -> str:
    """Repete uma palavra até a linha ocupar a largura do corpo, como num texto corrido."""
    ruler = Canvas(io.BytesIO())
    head, _, last = text.rpartition(" ")
    while ruler.stringWidth(f"{head} li {last}", "Helvetica", 11) <= width:
        head = f"{head} li"
    return f"{head} {last}"


def filled(text: str) -> str:
    return stretched(text, WIDTH - 140)


# Frase que segue na linha de baixo: a citação ali não abre artigo.
OPEN_LINES = {
    "connective": "Art. 5 O morador segue o disposto no",
    "comma": "Art. 5 Cumprido o prazo,",
    "full line": filled("Art. 5 O morador respeita os limites previstos"),
}
# Texto que já terminou, mesmo sem ponto: o artigo que vem depois é novo.
CLOSED_LINES = {
    "period": "Art. 5 O morador avisa.",
    "full line with period": filled("Art. 5 O morador respeita os limites previstos."),
    "question": "Art. 5 Quem responde?",
    "list without punctuation": "b) animais soltos",
    "list ending in e": "b) soltar animais; e",
    "capital letter at the end": "b) portaria do bloco A",
    "parenthesis": "Art. 5 O salao fecha as 22h (ver anexo)",
    "cover": "Aprovada em assembleia de 2020",
    "signature": "Joao Silva, sindico",
}
NEXT_ARTICLES = [("Art. 6 A multa e de R$ 100.", "Art. 6"), ("2.1. A multa e de R$ 100.", "2.1")]


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize("line", OPEN_LINES)
def test_a_reference_in_an_open_sentence_does_not_start_an_article(line: str, same_page: bool) -> None:
    first, second = OPEN_LINES[line], "Art. 9 da Lei e avisa."
    pages = [lines(first, second, step=14)] if same_page else [lines(first), lines(second)]

    blocks = read_pdf(make_pdf(*pages)).blocks

    assert [block.article for block in blocks] == ["Art. 5"] * (1 if same_page else 2)


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize(("following", "article"), NEXT_ARTICLES)
@pytest.mark.parametrize("line", CLOSED_LINES)
def test_an_article_after_finished_text_is_new(
    line: str, following: str, article: str, same_page: bool
) -> None:
    first = CLOSED_LINES[line]
    pages = [lines(first, following, step=14)] if same_page else [lines(first), lines(following)]

    blocks = read_pdf(make_pdf(*pages)).blocks

    assert [(block.text, block.article) for block in blocks][1] == (following, article)


def test_a_bold_reference_at_the_top_of_a_page_does_not_start_an_article() -> None:
    content = make_pdf(
        lines(OPEN_LINES["connective"]),
        both(lines("Art. 9 da Lei", font="Helvetica-Bold"), lines("e avisa.", top=105)),
    )

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5"] * 3


CLOSINGS = [
    "Vila Nova, 5 de maio de 2026.",
    "Imobiliaria Modelo Vila Nova, 1º de março de 2026.",
    "Joana Prates - Presidente",
    "Joao Silva, sindico",
    "Aprovado por Joana Prates, gerente.",
    "______________________",
]


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize("closing", CLOSINGS)
def test_a_closing_or_signature_has_no_article(closing: str, same_page: bool) -> None:
    body = lines("Art. 5 O morador avisa.")
    pages = [both(body, lines(closing, top=130))] if same_page else [body, lines(closing)]

    assert [block.article for block in read_pdf(make_pdf(*pages)).blocks] == ["Art. 5", None]


@pytest.mark.parametrize(
    "paragraph",
    ["Parágrafo único. Na repeticao, a multa dobra.", "A regra vale para visitantes."],
)
@pytest.mark.parametrize("gap", [36, 60])
def test_a_wide_space_between_paragraphs_keeps_the_article(paragraph: str, gap: int) -> None:
    content = make_pdf(lines("Art. 5 O morador avisa.", paragraph, step=gap))

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5"] * 2


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize(
    "paragraph",
    ["Parágrafo Único - A multa dobra.", "A partir de hoje, 5 de maio de 2026, a multa dobra."],
)
def test_a_paragraph_that_looks_like_a_closing_keeps_the_article(paragraph: str, same_page: bool) -> None:
    body = lines("Art. 5 O morador avisa.")
    pages = [both(body, lines(paragraph, top=130))] if same_page else [body, lines(paragraph)]

    assert [block.article for block in read_pdf(make_pdf(*pages)).blocks] == ["Art. 5"] * 2


def test_a_letterhead_on_the_first_page_only_keeps_the_article() -> None:
    content = make_pdf(
        both(lines("Edificio Exemplo", top=45), lines("Art. 5 O morador que sair")),
        lines("deve avisar a portaria.", "Parágrafo único. A portaria anota."),
    )

    assert [block.article for block in read_pdf(content).blocks] == [None, "Art. 5", "Art. 5", "Art. 5"]


def test_a_date_that_finishes_a_sentence_on_the_next_page_keeps_the_article() -> None:
    content = make_pdf(
        lines("Art. 5 A regra vale a partir da reuniao de"),
        lines("Vila Nova, 5 de maio de 2026."),
    )

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5"] * 2


LOOK_LIKE_CLOSINGS = [
    "Salão de Festas - O uso depende de reserva.",
    "Primeira Infração - Advertência por escrito.",
    "Animais Soltos \u2013 Multa de R$ 100.",
    "Aprovada por maioria, a obra comeca em 30 dias.",
    "A assembleia de Vila Nova, 5 de maio de 2026, fixou a multa.",
    "A chave fica com o porteiro ou, na falta, com o morador - Presidente",
]


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize("last", [True, False])
@pytest.mark.parametrize("paragraph", LOOK_LIKE_CLOSINGS)
def test_a_rule_that_looks_like_a_closing_keeps_the_article(
    paragraph: str, last: bool, same_page: bool
) -> None:
    body = lines("Art. 5 O morador avisa.")
    rest = lines(paragraph, *([] if last else ["A multa e de R$ 100."]), top=130)
    pages = [both(body, rest)] if same_page else [body, rest]

    articles = [block.article for block in read_pdf(make_pdf(*pages)).blocks]

    assert articles == ["Art. 5"] * (2 if last else 3)


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize(
    ("following", "article"),
    [("A multa e de R$ 100.", "Art. 5"), ("a) animais soltos;", "Art. 5"), ("Art. 6 A multa.", "Art. 6")],
)
@pytest.mark.parametrize("closing", CLOSINGS)
def test_a_closing_followed_by_a_rule_keeps_the_article(
    closing: str, following: str, article: str, same_page: bool
) -> None:
    body, rest = lines("Art. 5 O morador avisa."), lines(closing, following, top=130)
    pages = [both(body, rest)] if same_page else [body, rest]

    blocks = read_pdf(make_pdf(*pages)).blocks

    assert [block.article for block in blocks] == ["Art. 5", "Art. 5", article]


@pytest.mark.parametrize(
    "rest",
    [
        ["Joana Prates - Condominio Modelo Joao Silva - Portaria Modelo Ltda."],
        ["Seguradora Modelo S.A."],
        ["Aprovada por 34 das 40 casas.", "Joao Silva", "Síndico"],
        ["Assinada pelos titulares de 26 dos 30 apartamentos."],
    ],
)
def test_the_names_after_the_date_belong_to_the_closing(rest: list[str]) -> None:
    content = make_pdf(lines("Art. 5 O morador avisa.", "Vila Nova, 5 de maio de 2026.", *rest))

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5"] + [None] * (len(rest) + 1)


def test_people_listed_by_an_article_are_not_a_signature() -> None:
    content = make_pdf(lines("Art. 5 Respondem pela obra:", "Joao Silva, sindico", "Joana Prates, gerente"))

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5"] * 3


def written(*rows: tuple[float, float, str], size: float = 11) -> Draw:
    def draw(canvas: Canvas) -> None:
        canvas.setFont("Helvetica", size)
        for x, top, text in rows:
            canvas.drawString(x, HEIGHT - top, text)

    return draw


# Margem esquerda do corpo, margem direita e timbre.
LAYOUTS: dict[str, tuple[float, float, Draw]] = {
    "equal margins": (70, 70, lines()),
    "letterhead left of the body": (70, 70, written((40, 45, "Edificio Exemplo"))),
    "letterhead right of the body": (70, 85, written((470, 45, "Edificio Exemplo"))),
    "wider right margin": (57, 85, lines()),
    "much wider right margin": (57, 113, lines()),
    "wider left margin": (85, 57, lines()),
}
CITATIONS = [
    ("Art. 5 O morador respeita as regras da clausula", "2.1. do contrato e paga a multa de R$ 100."),
    ("Art. 5 O morador respeita as regras da Lei, seu", "Art. 9 do contrato e paga a multa de R$ 100."),
]


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize("wrapped", [True, False])
@pytest.mark.parametrize("citation", CITATIONS)
@pytest.mark.parametrize("layout", LAYOUTS)
def test_a_citation_in_a_paragraph_keeps_the_article_with_any_margins(
    layout: str, citation: tuple[str, str], wrapped: bool, same_page: bool
) -> None:
    left, right, letterhead = LAYOUTS[layout]
    first, second = stretched(citation[0], WIDTH - left - right), citation[1]
    before = "Art. 4 A portaria anota a entrada e a saida de"
    others = [(left, 80, stretched(before, WIDTH - left - right)), (left, 94, "visitantes.")]
    opening = both(letterhead, written(*(others if wrapped else []), (left, 130, first)))
    if same_page:
        content = make_pdf(both(opening, written((left, 144, second), (left, 180, "A multa dobra."))))
    else:
        content = make_pdf(
            opening, both(letterhead, written((left, 80, second), (left, 116, "A multa dobra.")))
        )

    blocks = read_pdf(content).blocks

    start = next(index for index, block in enumerate(blocks) if block.text.startswith("Art. 5"))
    assert {block.article for block in blocks[start:]} == {"Art. 5"}
    assert (f"{first} {second}" in [block.text for block in blocks]) == same_page


@pytest.mark.parametrize("citation", CITATIONS)
def test_a_citation_in_double_spaced_text_keeps_the_article(citation: tuple[str, str]) -> None:
    content = make_pdf(lines(filled(citation[0]), citation[1], step=24))

    assert {block.article for block in read_pdf(content).blocks} == {"Art. 5"}


@pytest.mark.parametrize("same_page", [True, False])
def test_an_article_after_a_full_line_without_punctuation_is_new(same_page: bool) -> None:
    first, second = filled("b) animais soltos nos elevadores"), "Art. 6 A multa e de R$ 100."
    pages = [lines(first, second, step=14)] if same_page else [lines(first), lines(second)]

    assert [block.article for block in read_pdf(make_pdf(*pages)).blocks] == [None, "Art. 6"]


def test_short_items_in_lowercase_without_punctuation_are_new() -> None:
    wrapped = [filled("1.1. O morador cuida da area comum e avisa"), "a portaria."]
    content = make_pdf(lines(*wrapped, "2.1. manter a garagem limpa", "2.2. pagar em dia", step=14))

    assert [block.article for block in read_pdf(content).blocks] == ["1.1", "2.1", "2.2"]


@pytest.mark.parametrize("size", [11, 18])
def test_a_letterhead_on_every_page_does_not_interrupt_the_article(size: float) -> None:
    letterhead = written((40, 45, "Edificio Exemplo"), size=size)
    content = make_pdf(
        both(letterhead, lines(filled("Art. 5 O morador respeita as regras da Lei, seu"))),
        both(letterhead, lines("Art. 9 do contrato e avisa.", "A multa dobra.")),
    )

    blocks = [block for block in read_pdf(content).blocks if block.text != "Edificio Exemplo"]

    assert [block.article for block in blocks] == ["Art. 5"] * 3


CITED_NUMBER = "2.1. O morador paga a multa."
# A palavra que anuncia o número deixa a frase aberta, mesmo com a citação seguida de maiúscula.
ANNOUNCED = [
    f"na {word}"
    for word in (
        "cláusula",
        "Cláusula",
        "CLÁUSULA",
        "Clausula",
        "Item",
        "item",
        "subitem",
        "Subitem",
        "Artigo",
    )
] + [f"nas {word}" for word in ("cláusulas", "Cláusulas", "itens", "Itens", "subitens", "artigos", "Artigos")]


def on_pages(first: str, *rest: str, same_page: bool) -> bytes:
    if same_page:
        return make_pdf(both(lines(first), lines(*rest, top=94, step=36)))
    return make_pdf(lines(first), lines(*rest))


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize("full", [True, False])
@pytest.mark.parametrize("announced", ANNOUNCED)
def test_a_number_announced_by_the_line_above_is_a_citation(
    announced: str, full: bool, same_page: bool
) -> None:
    line = f"Art. 5 O atraso segue o previsto {announced}"
    content = on_pages(filled(line) if full else line, CITED_NUMBER, "A multa dobra.", same_page=same_page)

    assert {block.article for block in read_pdf(content).blocks} == {"Art. 5"}


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize(
    ("line", "citation"),
    [
        ("Art. 5 O morador cumpre as regras da Lei 4.591,", "Art. 9 § 2º, e avisa."),
        ("Art. 5 O morador cumpre as regras do Codigo Civil, seu", "Art. 9 § 2º, e avisa."),
        ("Art. 5 O morador cumpre as regras do Codigo Civil, seu", "Art. 9 - inciso II."),
        ("Art. 5 O morador cumpre as regras do Codigo Civil, seu", "Art. 9º \u2013 inciso II."),
    ],
)
def test_a_citation_of_a_part_of_an_article_does_not_start_an_article(
    line: str, citation: str, same_page: bool
) -> None:
    content = on_pages(filled(line), citation, "A multa dobra.", same_page=same_page)

    assert {block.article for block in read_pdf(content).blocks} == {"Art. 5"}


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize(
    ("following", "article"),
    [
        (CITED_NUMBER, "2.1"),
        ("Cláusula 6 - Multa", "Cláusula 6"),
        ("Art. 6 § 1º A multa dobra.", "Art. 6"),
        ("Art. 6 - multa de R$ 100.", "Art. 6"),
    ],
)
@pytest.mark.parametrize("ending", ["na Cláusula 3.", "nos Itens;", "da Lei 4.591."])
def test_a_clause_after_a_finished_sentence_is_new(
    ending: str, following: str, article: str, same_page: bool
) -> None:
    content = on_pages(
        filled(f"Art. 5 O atraso segue o previsto {ending}"), following, "A multa dobra.", same_page=same_page
    )

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5", article, article]


def contract(first: str, *, letterhead: Draw | None = None) -> Draw:
    return both(
        letterhead or lines(),
        lines(first, top=80, font="Helvetica-Bold"),
        lines("Joana contrata Joao.", top=110),
        lines("Cláusula 1 - Prazo", top=140, font="Helvetica-Bold"),
        lines("O prazo e de um ano.", top=170),
        lines("Disposicoes gerais", top=300, font="Helvetica-Bold"),
        lines("O foro e o da cidade.", "Vila Nova, 5 de maio de 2026.", top=330),
    )


CONTRACT_ARTICLES = [None, None, "Cláusula 1", "Cláusula 1", None, None, None]


@pytest.mark.parametrize("letterhead", [None, written((40, 45, "Edificio Exemplo"), size=18)])
@pytest.mark.parametrize("titles", [("CONTRATO", "CONTRATO"), ("ANEXO I", "ANEXO II")])
def test_a_section_repeated_at_the_same_height_ends_the_article(
    titles: tuple[str, str], letterhead: Draw | None
) -> None:
    content = make_pdf(*[contract(title, letterhead=letterhead) for title in titles])

    blocks = [block for block in read_pdf(content).blocks if block.text != "Edificio Exemplo"]

    assert [block.article for block in blocks] == CONTRACT_ARTICLES * 2


def test_a_closing_repeated_at_the_same_height_is_still_a_closing() -> None:
    signed = lines("Vila Nova, 5 de maio de 2026.", "Joao Silva, sindico", top=300)
    content = make_pdf(
        both(lines("Art. 1 O morador avisa."), signed), both(lines("Art. 2 A portaria anota."), signed)
    )

    articles = [block.article for block in read_pdf(content).blocks]

    assert articles == ["Art. 1"] * 3 + ["Art. 2", None, None]


def test_a_body_line_repeated_by_chance_stays_in_its_paragraph() -> None:
    repeated = "avisa a portaria com antecedencia e segue o"
    first = ["Art. 5 O morador que muda", repeated, "horario de carga."]
    second = ["Art. 6 O visitante que entra", repeated, "Art. 9 da Lei e do regimento."]
    content = make_pdf(lines(*first, step=14), lines(*second, step=14))

    assert [(block.text, block.article) for block in read_pdf(content).blocks] == [
        (" ".join(first), "Art. 5"),
        (" ".join(second), "Art. 6"),
    ]


def test_the_text_of_two_copies_at_the_foot_is_not_a_footer() -> None:
    def copy(title: str) -> list[Draw]:
        first = both(
            lines(title, font="Helvetica-Bold"), at_foot("Art. 5 O atraso segue", "o previsto na Cláusula")
        )
        return [first, lines("2.1. O morador paga a multa.")]

    blocks = read_pdf(make_pdf(*copy("Primeira via"), *copy("Segunda via"))).blocks

    assert [block.article for block in blocks] == [None, "Art. 5", "Art. 5"] * 2
    assert blocks[1].text == "Art. 5 O atraso segue o previsto na Cláusula"


def test_the_text_of_two_copies_at_the_top_is_not_a_letterhead() -> None:
    def copy(title: str) -> list[Draw]:
        body = written((70, 60, "O morador segue as regras da Lei 4.591,"), (70, 74, "Art. 9 § 2º, e avisa."))
        return [lines("Art. 5 A portaria anota."), both(body, lines(title, top=200))]

    blocks = read_pdf(make_pdf(*copy("Primeira via."), *copy("Segunda via."))).blocks

    assert [block.article for block in blocks] == ["Art. 5"] * 6
    assert blocks[1].text == "O morador segue as regras da Lei 4.591, Art. 9 § 2º, e avisa."


def test_a_section_title_at_the_foot_of_two_copies_ends_the_article() -> None:
    def copy(title: str) -> Draw:
        section = lines("Disposicoes gerais", top=HEIGHT - 52, font="Helvetica-Bold")
        return both(lines(title, font="Helvetica-Bold"), lines("Art. 5 O morador avisa.", top=110), section)

    blocks = read_pdf(make_pdf(copy("Primeira via"), copy("Segunda via"))).blocks

    assert [block.article for block in blocks] == [None, "Art. 5", None] * 2


Row = tuple[float, str, float, bool]


def paper(*rows: Row) -> Callable[[int], Draw]:
    """Timbre ou rodapé: altura, texto com {n} no lugar do número da página, letra e negrito."""

    def page(number: int) -> Draw:
        def draw(canvas: Canvas) -> None:
            for top, text, size, bold in rows:
                canvas.setFont("Helvetica-Bold" if bold else "Helvetica", size)
                canvas.drawString(70, HEIGHT - top, text.format(n=number))

        return draw

    return page


def foot(*rows: Row) -> Callable[[int], Draw]:
    return paper(*[(HEIGHT - height, text, size, bold) for height, text, size, bold in rows])


PAPERS = {
    "bold footer": foot((40, "Edificio Exemplo", 11, True)),
    "footer in three lines": foot(
        (80, "Rua Modelo, 100", 11, False), (66, "Tel 1", 11, False), (52, "site", 11, False)
    ),
    "bold letterhead in four lines": paper(
        *[
            (45 + 13 * i, text, 11, True)
            for i, text in enumerate(["Edificio Exemplo", "Rua A", "Tel 1", "site"])
        ]
    ),
    "large letterhead below a logo": paper((85, "Edificio Exemplo", 18, False)),
    "name and bold title": paper((45, "Edificio Exemplo", 11, False), (80, "Regimento Interno", 11, True)),
    "changing line above the letterhead": paper(
        (30, "Folha {n}", 11, False), (50, "Edificio Exemplo", 18, True)
    ),
    "bold changing line": paper((30, "Edificio Exemplo - Folha {n}", 11, True)),
    "changing number at the foot": foot((52, "Rua Modelo, 100", 11, False), (38, "{n}/2", 11, False)),
    "four small lines above the page number": foot(
        *[(82 - 11 * i, text, 8, False) for i, text in enumerate(["Rua A", "Tel 1", "site", "Bairro B"])],
        (30, "Edificio Exemplo Página {n}", 8, False),
    ),
}


def own_blocks(content: bytes, sheet: Callable[[int], Draw]) -> list[Block]:
    """Tira os blocos do timbre, depois de conferir que nenhum sumiu do documento."""
    printed = {text for text in texts_of(make_pdf(sheet(1), sheet(2))) if "Página" not in text}
    blocks = read_pdf(content).blocks
    assert printed <= {block.text for block in blocks}
    return [block for block in blocks if block.text not in printed]


@pytest.mark.parametrize("closing", [[], ["Vila Nova, 5 de maio de 2026."]])
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("Art. 5 O morador que sair", "deve avisar a portaria."),
        ("Art. 5 O morador segue o disposto no", "Art. 9 da Lei e avisa."),
    ],
)
@pytest.mark.parametrize("sheet", PAPERS)
def test_a_printed_letterhead_or_footer_does_not_interrupt_the_article(
    sheet: str, first: str, second: str, closing: list[str]
) -> None:
    draw = PAPERS[sheet]
    content = make_pdf(
        both(draw(1), lines(*[filled("Art. 4 A portaria anota.")] * 4, first, top=130)),
        both(draw(2), lines(second, "A multa dobra.", *closing, top=130)),
    )

    blocks = own_blocks(content, draw)

    assert [block.article for block in blocks] == ["Art. 4"] * 4 + ["Art. 5"] * 3 + [None] * len(closing)


@pytest.mark.parametrize("titles", [("CONTRATO", "CONTRATO"), ("ANEXO I", "ANEXO II")])
@pytest.mark.parametrize("sheet", PAPERS)
def test_copies_on_printed_paper_follow_the_normal_rule(sheet: str, titles: tuple[str, str]) -> None:
    def copy(title: str) -> Draw:
        return both(
            lines(title, top=130, font="Helvetica-Bold"),
            lines("Cláusula 1 - Prazo", top=160, font="Helvetica-Bold"),
            lines("O prazo e de um ano.", top=190),
            lines("Disposicoes gerais", top=300, font="Helvetica-Bold"),
            lines("O foro e o da cidade.", "Vila Nova, 5 de maio de 2026.", top=330),
        )

    draw = PAPERS[sheet]
    content = make_pdf(*[both(draw(number), copy(title)) for number, title in enumerate(titles, start=1)])

    articles = [block.article for block in own_blocks(content, draw)]

    assert articles == [None, "Cláusula 1", "Cláusula 1", None, None, None] * 2


def test_forms_with_the_same_title_and_section_end_the_article() -> None:
    def form(unit: str) -> Draw:
        return both(
            lines("VISTORIA", font="Helvetica-Bold"),
            lines(f"Unidade {unit}", top=110),
            lines("Observacoes", top=300, font="Helvetica-Bold"),
        )

    content = make_pdf(lines("Art. 5 O morador avisa."), form("um"), form("dois"))

    assert [block.article for block in read_pdf(content).blocks] == ["Art. 5"] + [None] * 6


def test_numbered_chapters_at_the_top_of_each_page_end_the_article() -> None:
    content = make_pdf(
        *[
            both(
                lines(f"Capítulo {n}", font="Helvetica-Bold"),
                lines(f"Texto {n}.", f"Art. {n} Regra.", top=110),
            )
            for n in (1, 2)
        ]
    )

    articles = [block.article for block in read_pdf(content).blocks]

    assert articles == [None, None, "Art. 1", None, None, "Art. 2"]


@pytest.mark.parametrize("same_page", [True, False])
@pytest.mark.parametrize(
    ("line", "following", "article"),
    [
        ("2.1. A portaria confere os itens", "2.2. O morador assina a lista.", "2.2"),
        ("Art. 5 A portaria le os artigos", "Art. 6 O morador assina a lista.", "Art. 6"),
        ("2.1. O morador segue os itens", "2.2. e 2.3. do contrato.", "2.1"),
        ("2.1. O morador segue os itens", "4.2. O prazo e de um ano.", "2.1"),
    ],
)
def test_the_next_number_in_sequence_is_a_new_item(
    line: str, following: str, article: str, same_page: bool
) -> None:
    content = on_pages(line, following, "A multa dobra.", same_page=same_page)

    blocks = read_pdf(content).blocks

    assert blocks[-1].article == article
    assert (blocks[0].text == line) == (not same_page or article != "2.1")


def test_a_repeated_line_at_the_foot_does_not_interrupt_the_article() -> None:
    address = at_foot("Rua Modelo, 100")
    content = make_pdf(
        both(lines(filled("Art. 5 O morador respeita as regras da Lei, seu")), address),
        both(lines("Art. 9 do contrato e avisa.", "A multa dobra."), address),
    )

    blocks = [block for block in read_pdf(content).blocks if block.text != "Rua Modelo, 100"]

    assert [block.article for block in blocks] == ["Art. 5"] * 3


def test_a_letterhead_above_a_table_on_every_page_keeps_the_article() -> None:
    letterhead = written((40, 45, "Edificio Exemplo"), size=18)
    content = make_pdf(
        both(letterhead, lines("Art. 5 As vagas seguem a tabela.")),
        both(letterhead, table([["Vaga", "Casa"], ["1", "10"]], [90, 90])),
        both(letterhead, table([["Vaga", "Casa"], ["2", "20"]], [90, 90])),
    )

    tables = [block for block in read_pdf(content).blocks if block.kind == "table"]

    assert [block.article for block in tables] == ["Art. 5"] * 2


def footer(number: int, total: str = "") -> Draw:
    def draw(canvas: Canvas) -> None:
        canvas.setFont("Helvetica", 8)
        canvas.drawString(70, 37, f"Edificio Exemplo Página {number}{total}")

    return draw


def at_foot(*texts: str) -> Draw:
    return lines(*texts, top=HEIGHT - 52 - 14 * (len(texts) - 1), step=14)


def texts_of(content: bytes) -> list[str]:
    return [block.text for block in read_pdf(content).blocks]


def test_removes_only_the_footer_at_the_bottom_of_the_page() -> None:
    content = make_pdf(both(lines("Ver o anexo na Página 3"), footer(1)))

    document = read_pdf(content)

    assert [block.text for block in document.blocks] == ["Ver o anexo na Página 3"]
    assert "Edificio Exemplo Página 1" in document.pages[0].text


@pytest.mark.parametrize("total", ["", " de 2"])
def test_removes_a_footer_repeated_on_every_page(total: str) -> None:
    content = make_pdf(*[both(lines(f"Texto {n}."), footer(n, total)) for n in (1, 2)])

    assert texts_of(content) == ["Texto 1.", "Texto 2."]


@pytest.mark.parametrize("number", [1, 3])
def test_keeps_a_body_line_at_the_foot_of_a_single_page(number: int) -> None:
    line = f"A planta aprovada consta na Página {number}"

    assert texts_of(make_pdf(both(lines("Texto."), at_foot(line)))) == ["Texto.", line]


def test_a_file_whose_only_line_is_at_the_foot_has_text() -> None:
    assert texts_of(make_pdf(at_foot("Consta na Página 1"))) == ["Consta na Página 1"]


def test_keeps_a_body_line_at_the_foot_above_the_real_footer() -> None:
    line = "A planta aprovada consta na Página 1"
    content = make_pdf(both(at_foot(line), footer(1)), both(lines("Fim."), footer(2)))

    assert texts_of(content) == [line, "Fim."]


@pytest.mark.parametrize("number", [2, 3])
def test_keeps_a_body_line_at_the_foot_when_nothing_repeats_it(number: int) -> None:
    line = f"A planta aprovada consta na Página {number}"

    assert texts_of(make_pdf(lines("Texto."), at_foot(line))) == ["Texto.", line]


def test_does_not_cut_the_last_line_of_a_paragraph_at_the_foot() -> None:
    content = make_pdf(at_foot("O quadro de vagas esta na", "Página 1"))

    assert texts_of(content) == ["O quadro de vagas esta na Página 1"]


def test_keeps_close_words_apart() -> None:
    def draw(canvas: Canvas) -> None:
        canvas.setFont("Helvetica", 11)
        canvas.drawString(70, 700, "Limite")
        canvas.drawString(70 + canvas.stringWidth("Limite", "Helvetica", 11) + 2, 700, "Franquia")

    assert read_pdf(make_pdf(draw)).blocks[0].text == "Limite Franquia"


def test_reads_a_bordered_table_with_another_layout_without_repeating_its_text() -> None:
    rows = [["Item", "Prazo", "Custo"], ["Portao", "2 dias", ""], ["Bomba", "", "R$ 90,00"]]
    content = make_pdf(both(lines("Antes da tabela."), table(rows, [150, 80, 90]), lines("Depois.", top=300)))

    blocks = read_pdf(content).blocks

    assert [block.kind for block in blocks] == ["text", "table", "text"]
    assert blocks[1].rows == tuple(map(tuple, rows))
    assert [blocks[0].text, blocks[2].text] == ["Antes da tabela.", "Depois."]


def test_a_box_around_a_notice_is_not_a_table() -> None:
    content = make_pdf(table([["Acesso restrito"]], [200]))

    assert read_pdf(content).blocks == (Block("text", "Acesso restrito", 1, 0),)


@pytest.mark.parametrize(
    ("page", "reason"),
    [(lines(), SkipReason.NO_TEXT), (image, SkipReason.ONLY_IMAGE)],
)
def test_lists_a_page_without_text_with_the_reason(page: Draw, reason: SkipReason) -> None:
    document = read_pdf(make_pdf(lines("Primeira."), page, lines("Terceira.")))

    assert document.skipped == (Skipped(2, reason),)
    assert len(document.pages) == 3
    assert [block.page for block in document.blocks] == [1, 3]


def test_a_page_with_only_a_footer_has_no_text() -> None:
    content = make_pdf(both(lines("Primeira."), footer(1)), both(image, footer(2)))

    assert read_pdf(content).skipped == (Skipped(2, SkipReason.ONLY_IMAGE),)


def test_reads_the_text_and_reports_the_image() -> None:
    document = read_pdf(make_pdf(both(lines("Texto ao lado da foto."), image)))

    assert [block.text for block in document.blocks] == ["Texto ao lado da foto."]
    assert document.skipped == (Skipped(1, SkipReason.UNREAD_IMAGE),)


def valid_pdf() -> bytes:
    return make_pdf(lines("Um documento comum."), lines("Segunda pagina."))


REFUSED: dict[str, tuple[Callable[[], bytes], Refusal]] = {
    "encrypted": (lambda: make_pdf(lines("Segredo."), encrypt="senha"), Refusal.ENCRYPTED),
    "empty": (lambda: b"", Refusal.EMPTY),
    "not a pdf": (lambda: b"PK\x03\x04 planilha renomeada para .pdf", Refusal.NOT_PDF),
    "truncated": (lambda: valid_pdf()[:-200], Refusal.CORRUPTED),
    "garbage": (lambda: b"%PDF-1.7\nnada aqui\n%%EOF", Refusal.CORRUPTED),
    "missing page": (lambda: valid_pdf().replace(b"/Count 2", b"/Count 3"), Refusal.CORRUPTED),
    "no text": (lambda: make_pdf(image, lines()), Refusal.NO_TEXT),
    "too large": (lambda: b"%PDF-" + bytes(20 * 1024 * 1024), Refusal.TOO_LARGE),
    "too many pages": (lambda: make_pdf(*[lines("Página.")] * 201), Refusal.TOO_MANY_PAGES),
}


@pytest.mark.parametrize("case", REFUSED)
def test_refuses_a_bad_file_and_reads_the_next_one(case: str) -> None:
    build, code = REFUSED[case]

    assert refusal_of(build()) == code
    assert len(read_pdf(valid_pdf()).pages) == 2


def test_accepts_a_file_at_the_page_limit() -> None:
    assert len(read_pdf(make_pdf(*[lines("Página.")] * 200)).pages) == 200


def test_every_refusal_has_its_own_portuguese_code() -> None:
    assert {code for _, code in REFUSED.values()} == set(Refusal)
    assert all(re.fullmatch(r"[A-Z]+(_[A-Z]+)*", code.value) for code in Refusal)


def test_marks_the_letterhead_blocks() -> None:
    pages = [lines("Administradora Modelo", top=40), lines("Administradora Modelo", top=40)]
    content = make_pdf(
        both(pages[0], lines("Primeira folha.", top=200)),
        both(pages[1], lines("Segunda folha.", top=230)),
    )
    assert [(block.text, block.repeated) for block in read_pdf(content).blocks] == [
        ("Administradora Modelo", True),
        ("Primeira folha.", False),
        ("Administradora Modelo", True),
        ("Segunda folha.", False),
    ]


@pytest.mark.parametrize("name", ["pdfminer.pdfinterp", "pdfplumber.page", "pypdfium2"])
def test_the_reader_libraries_do_not_write_to_the_logs(name: str) -> None:
    assert not logging.getLogger(name).isEnabledFor(logging.CRITICAL)


def test_a_block_knows_where_its_lines_broke() -> None:
    block = read_pdf(
        make_pdf(lines("O acesso ao salão é", "feito pela portaria", "social.", step=14))
    ).blocks[0]
    assert [block.text[at] for at in block.breaks] == [" ", " "]
    assert block.text[: block.breaks[0]] == "O acesso ao salão é"
