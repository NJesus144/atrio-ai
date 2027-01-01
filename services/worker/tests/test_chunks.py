import hashlib
import itertools
import json
import re
import textwrap
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
import yaml
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Paragraph, Table, TableStyle
from shared_reading import read_once
from test_ingestion import HEIGHT, make_pdf

from atrio_worker.ingestion import (
    Block,
    Chunk,
    Document,
    DocumentSource,
    Doubt,
    NotTable,
    RefusedTable,
    Skipped,
    SkipReason,
    Split,
    read_pdf,
    split_document,
)
from atrio_worker.ingestion.document import BlockKind
from atrio_worker.ingestion.patterns import NAMED_HEADING, WORD_NUMBER

ROOT = Path(__file__).resolve().parents[3]
BUILDINGS = ROOT / "corpus" / "predios"
LIMIT = 2000
SOURCE = DocumentSource("doc", "predio", "ata", "Título do documento")


@pytest.fixture(scope="module")
def corpus() -> dict[str, tuple[Document, Split]]:
    result: dict[str, tuple[Document, Split]] = {}
    for sheet in sorted(BUILDINGS.glob("*/ficha.yaml")):
        for entry in yaml.safe_load(sheet.read_text(encoding="utf-8"))["documentos"]:
            path = sheet.parent / "pdfs" / f"{entry['id']}.pdf"
            document = read_once(path.read_bytes())
            source = DocumentSource(entry["id"], sheet.parent.name, entry["tipo"], entry["titulo"])
            result[entry["id"]] = document, split_document(document, source, LIMIT)
    return result


def squash(text: str) -> str:
    return "".join(text.split())


def normalize(text: str) -> str:
    return " ".join(text.split())


def block(text: str, page: int = 1, article: str | None = None, kind: BlockKind = "text") -> Block:
    return Block(kind, text, page, 0, article)


def heading(text: str, page: int = 1, article: str | None = None) -> Block:
    return block(text, page, article, "heading")


def table(
    rows: Sequence[Sequence[str]],
    pages: Sequence[int] | None = None,
    article: str | None = None,
    doubts: tuple[Doubt, ...] = (),
    source_text: str = "original",
) -> Block:
    cells = tuple(tuple(row) for row in rows)
    row_pages = tuple(pages or [1] * len(cells))
    text = "\n".join(" | ".join(row) for row in cells)
    return Block(
        "table",
        text,
        row_pages[0],
        0,
        article,
        rows=cells,
        row_pages=row_pages,
        source_text=source_text,
        doubts=doubts,
    )


def split(*blocks: Block, limit: int = LIMIT, source: DocumentSource = SOURCE) -> tuple[Chunk, ...]:
    return split_document(Document("hash", (), blocks, ()), source, limit).chunks


def sentences(count: int, word: str = "item") -> str:
    return " ".join(f"Frase {word} número {number} termina aqui." for number in range(count))


# Corpus


def test_keeps_all_block_text_of_the_50_documents(corpus: dict[str, tuple[Document, Split]]) -> None:
    assert len(corpus) == 50
    for name, (document, result) in corpus.items():
        everything = squash("".join(chunk.text for chunk in result.chunks))
        for item in document.blocks:
            assert squash(item.text) in everything, (name, item.text)
        assert all(len(chunk.text) <= LIMIT for chunk in result.chunks), name


def test_finds_every_evidence_quote_in_one_chunk_on_its_page(
    corpus: dict[str, tuple[Document, Split]],
) -> None:
    questions: list[Any] = []
    for path in sorted((ROOT / "eval" / "golden").glob("*.json")):
        questions += json.loads(path.read_text(encoding="utf-8"))["questions"]
    quotes = [
        alternative
        for question in questions
        for group in question["evidence_groups"]
        for alternative in group["alternatives"]
    ]
    assert (len(questions), len(quotes)) == (60, 86)

    def read(text: str) -> str:
        # A barra entre células é da montagem do trecho; o documento não a tem.
        return normalize(text.replace("|", " "))

    for quote in quotes:
        _, result = corpus[quote["document"]]
        assert any(
            read(quote["quote"]) in read(chunk.text) and quote["page"] in chunk.pages
            for chunk in result.chunks
        ), quote


def test_an_article_over_two_pages_cites_both(corpus: dict[str, tuple[Document, Split]]) -> None:
    _, result = corpus["aurora-regimento"]
    [chunk] = [chunk for chunk in result.chunks if chunk.article == "Art. 14"]
    assert chunk.pages == (1, 2)
    first, second = chunk.parts[-2:]
    assert (first.page, second.page) == (1, 2)
    assert second.text.startswith("área da piscina")
    assert first.text + second.separator + second.text in chunk.text


def test_splits_the_corpus_into_the_same_ids_twice(corpus: dict[str, tuple[Document, Split]]) -> None:
    for name, (document, result) in corpus.items():
        first = result.chunks[0]
        source = DocumentSource(name, first.building, first.doc_type, first.document_title)
        assert split_document(document, source, LIMIT) == result
    ids = [chunk.id for _, result in corpus.values() for chunk in result.chunks]
    assert len(ids) == len(set(ids))


# Divisão


def test_short_articles_stay_apart() -> None:
    chunks = split(block("Art. 1º Um.", article="Art. 1º"), block("Art. 2º Dois.", article="Art. 2º"))
    assert [(chunk.article, chunk.text) for chunk in chunks] == [
        ("Art. 1º", "Art. 1º Um."),
        ("Art. 2º", "Art. 2º Dois."),
    ]


def test_the_paragraphs_of_one_article_stay_together() -> None:
    [chunk] = split(
        block("Art. 1º Um.", article="Art. 1º"), block("Parágrafo único. Dois.", article="Art. 1º")
    )
    assert chunk.text == "Art. 1º Um.\nParágrafo único. Dois."


def test_without_numbering_each_section_is_a_chunk_and_so_is_what_comes_before() -> None:
    chunks = split(
        block("ATA", kind="title"),
        block("Aos vinte dias."),
        heading("1. Piscina"),
        block("Primeiro."),
        block("Segundo."),
        heading("2. Garagem"),
        block("Terceiro."),
    )
    assert [chunk.text for chunk in chunks] == [
        "ATA\nAos vinte dias.",
        "1. Piscina\nPrimeiro.\nSegundo.",
        "2. Garagem\nTerceiro.",
    ]
    assert [chunk.section for chunk in chunks] == [(), ("1. Piscina",), ("2. Garagem",)]
    assert [chunk.order for chunk in chunks] == [0, 1, 2]


def test_consecutive_headings_make_the_section_path() -> None:
    chunks = split(
        heading("CAPÍTULO I"),
        heading("Seção I"),
        block("Art. 1º Um.", article="Art. 1º"),
        block("Art. 2º Dois.", article="Art. 2º"),
    )
    assert [chunk.section for chunk in chunks] == [("CAPÍTULO I", "Seção I")] * 2
    assert chunks[0].text == "CAPÍTULO I\nSeção I\nArt. 1º Um."


def test_a_numbered_heading_goes_with_its_first_item_only() -> None:
    chunks = split(
        heading("Cláusula 1 \u2013 Preço", article="Cláusula 1"),
        block("1.1. Um.", article="1.1"),
        block("1.2. Dois.", article="1.2"),
    )
    assert [(chunk.article, chunk.text) for chunk in chunks] == [
        ("1.1", "Cláusula 1 \u2013 Preço\n1.1. Um."),
        ("1.2", "1.2. Dois."),
    ]


def test_bold_articles_are_not_joined_as_headings() -> None:
    chunks = split(
        heading("Art. 1º Um.", article="Art. 1º"),
        heading("Art. 2º Dois.", article="Art. 2º"),
        block("Art. 3º Três.", article="Art. 3º"),
    )
    assert [chunk.article for chunk in chunks] == ["Art. 1º", "Art. 2º", "Art. 3º"]


def test_the_section_path_does_not_carry_the_previous_bold_article() -> None:
    chunks = split(
        heading("CAPÍTULO I"),
        heading("Art. 1º Um.", article="Art. 1º"),
        heading("Art. 2º Dois.", article="Art. 2º"),
        block("Art. 3º Três.", article="Art. 3º"),
    )
    assert [chunk.section for chunk in chunks] == [
        ("CAPÍTULO I", "Art. 1º Um."),
        ("CAPÍTULO I", "Art. 2º Dois."),
        ("CAPÍTULO I",),
    ]


def test_the_search_text_keeps_the_headings_that_are_not_in_the_section_path() -> None:
    letterhead = Block("heading", "Administradora Modelo", 1, 0, repeated=True)
    first, last = split(letterhead, block("ATA DE REUNIÃO", kind="title"), block("Aberta."))
    assert first.search_text == "Título do documento\nATA DE REUNIÃO\nAberta."
    assert last.search_text == "Título do documento\nAdministradora Modelo"


def test_a_repeated_letterhead_does_not_cut_an_article_and_is_not_lost() -> None:
    letterhead = Block("heading", "Administradora Modelo", 1, 0, repeated=True)
    chunks = split(
        letterhead,
        block("Art. 1º O começo que", article="Art. 1º"),
        Block("heading", "Administradora Modelo", 2, 0, "Art. 1º", repeated=True),
        block("continua na outra folha.", 2, "Art. 1º"),
    )
    assert [(chunk.text, chunk.pages) for chunk in chunks] == [
        ("Art. 1º O começo que continua na outra folha.", (1, 2)),
        ("Administradora Modelo", (1,)),
    ]


# Tamanho


def test_cuts_between_paragraphs_before_cutting_between_sentences() -> None:
    first, second = sentences(3), sentences(3, "outro")
    chunks = split(block(first, article="Art. 1º"), block(second, article="Art. 1º"), limit=len(first) + 50)
    assert [chunk.text for chunk in chunks] == [first, second]


def test_cuts_a_long_paragraph_between_sentences() -> None:
    text = sentences(100)
    chunks = split(block(text, article="Art. 1º"))
    assert len(chunks) > 1
    assert all(len(chunk.text) <= LIMIT and chunk.text.endswith("aqui.") for chunk in chunks)
    assert " ".join(chunk.text for chunk in chunks) == text
    assert {chunk.article for chunk in chunks} == {"Art. 1º"}


def test_does_not_take_an_abbreviation_for_the_end_of_a_sentence() -> None:
    chunks = split(block("Um texto do Sr. Fulano. Outra frase curta."), limit=30)
    assert [chunk.text for chunk in chunks] == ["Um texto do Sr. Fulano.", "Outra frase curta."]


def test_a_sentence_over_two_pages_is_not_cut_at_the_page_turn() -> None:
    chunks = split(
        block("Uma frase curta. A segunda começa", 1),
        block("aqui e termina na outra folha.", 2),
        limit=55,
    )
    assert [chunk.text for chunk in chunks] == [
        "Uma frase curta.",
        "A segunda começa aqui e termina na outra folha.",
    ]
    assert [chunk.pages for chunk in chunks] == [(1,), (1, 2)]


def test_keeps_the_heading_with_the_start_of_a_long_section() -> None:
    chunks = split(heading("1. Piscina"), block(sentences(100)))
    assert chunks[0].text.startswith("1. Piscina\nFrase item número 0")
    assert all(chunk.section == ("1. Piscina",) for chunk in chunks)


def test_cuts_a_sentence_or_a_word_larger_than_the_limit() -> None:
    text = f"{'palavra ' * 30}{'x' * 95}"
    chunks = split(block(text), limit=40)
    assert all(len(chunk.text) <= 40 for chunk in chunks)
    assert squash("".join(chunk.text for chunk in chunks)) == squash(text)


# Tabelas

HEADER = ("Item", "Valor")
ROWS = [(f"linha {number}", f"{number},00") for number in range(12)]


def test_splits_a_table_between_rows_and_repeats_the_header() -> None:
    pages = [1] * 7 + [2] * 6
    chunks = split(
        table([HEADER, *ROWS], pages, doubts=(Doubt.ROWS,), source_text="texto original"), limit=60
    )
    assert len(chunks) > 2
    for chunk in chunks:
        lines = chunk.text.split("\n")
        assert len(chunk.text) <= 60
        assert lines[0] == "Item | Valor"
        assert all(tuple(line.split(" | ")) in ROWS for line in lines[1:])
        assert chunk.doubts == (Doubt.ROWS,)
        assert chunk.table_sources == ("texto original",)
        assert not chunk.incomplete_table
    assert [line for chunk in chunks for line in chunk.text.split("\n")[1:]] == [
        " | ".join(row) for row in ROWS
    ]
    # O cabeçalho repetido é uma cópia: não faz o trecho da folha 2 citar a folha 1.
    assert chunks[0].pages == (1,) and chunks[-1].pages == (2,)
    assert chunks[-1].parts[0].repeated_header and chunks[-1].parts[0].page == 1


def test_a_table_goes_whole_to_the_next_chunk_before_being_split() -> None:
    before = sentences(2)
    rows = [HEADER, *ROWS[:3]]
    chunks = split(block(before), table(rows), limit=len(before) + 20)
    assert chunks[0].text == before
    assert chunks[1].text == "\n".join(" | ".join(row) for row in rows)


def test_a_row_that_only_fits_without_the_header_stays_whole() -> None:
    long_row = ("a " * 20 + "fim", "1")
    chunks = split(table([HEADER, ("curta", "2"), long_row]), limit=50)
    assert " | ".join(long_row) in [chunk.text for chunk in chunks]
    assert [chunk.incomplete_table for chunk in chunks][-1]


def test_a_row_that_fits_exactly_with_the_header_takes_it() -> None:
    row = ("y" * 20, "1")
    limit = len("Item | Valor\n" + " | ".join(row))
    chunks = split(table([HEADER, ("x" * 20, "2"), row]), limit=limit)
    assert [chunk.text.split("\n")[0] for chunk in chunks] == ["Item | Valor"] * 2
    assert not any(chunk.incomplete_table for chunk in chunks)


def test_a_row_larger_than_the_limit_is_cut_and_flagged() -> None:
    long_row = ("muito " * 40, "1")
    chunks = split(table([HEADER, long_row, ("curta", "2")]), limit=60)
    assert all(len(chunk.text) <= 60 for chunk in chunks)
    cut = [chunk for chunk in chunks if "muito" in chunk.text]
    assert len(cut) > 1
    assert all(chunk.incomplete_table and chunk.text.startswith("Item | Valor") for chunk in cut)


def test_a_header_alone_is_not_left_behind_the_text_before_the_table() -> None:
    chunks = split(block("Antes da tabela."), table([HEADER, ("x" * 20, "1")]), limit=40)
    assert [chunk.text for chunk in chunks] == ["Antes da tabela.", f"Item | Valor\n{'x' * 20} | 1"]


# O que cada trecho guarda


def test_keeps_the_metadata_and_the_two_texts() -> None:
    [chunk] = split(heading("1. Piscina"), block("Art. 1º Um.", article="Art. 1º"))
    assert (chunk.document_id, chunk.building, chunk.doc_type) == ("doc", "predio", "ata")
    assert chunk.document_title == "Título do documento"
    assert (chunk.section, chunk.article, chunk.pages) == (("1. Piscina",), "Art. 1º", (1,))
    assert chunk.text == "1. Piscina\nArt. 1º Um."
    assert chunk.search_text == "Título do documento\n1. Piscina\nArt. 1º Um."


def test_the_result_carries_skipped_pages_and_refused_tables() -> None:
    skipped = (Skipped(2, SkipReason.NO_TEXT),)
    refused = (RefusedTable(1, NotTable.LIST),)
    result = split_document(Document("hash", (), (block("Um."),), skipped, refused), SOURCE, LIMIT)
    assert (result.skipped, result.refused_tables) == (skipped, refused)


def test_ids_depend_on_document_content_and_configuration() -> None:
    document = Document("hash", (), (block(sentences(3)),), ())
    ids = {chunk.id for chunk in split_document(document, SOURCE, LIMIT).chunks}
    assert ids == {chunk.id for chunk in split_document(document, SOURCE, LIMIT).chunks}
    others = [
        split_document(document, DocumentSource("outro", "predio", "ata", "T"), LIMIT),
        split_document(document, DocumentSource("doc", "outro", "ata", "T"), LIMIT),
        split_document(Document("outro", (), document.blocks, ()), SOURCE, LIMIT),
        split_document(document, SOURCE, LIMIT - 1),
    ]
    for other in others:
        assert ids.isdisjoint(chunk.id for chunk in other.chunks)


# Documentos sorteados


def draws(seed: int) -> Iterator[int]:
    counter = 0
    while True:
        digest = hashlib.sha256(f"{seed}:{counter}".encode()).digest()
        yield int.from_bytes(digest[:4])
        counter += 1


def random_document(seed: int, limit: int) -> tuple[Block, ...]:
    source = draws(seed)

    def pick(low: int, high: int) -> int:
        return low + next(source) % (high - low + 1)

    def word() -> str:
        size = pick(limit, limit * 3) if pick(0, 30) == 0 else pick(1, 9)
        ending = ("", "", "", ".", ":", ";")[pick(0, 5)]
        return ("Ab" if pick(0, 3) == 0 else "cd") + "e" * size + ending

    def words(low: int, high: int) -> str:
        return " ".join(word() for _ in range(pick(low, high)))

    blocks: list[Block] = []
    page, article, numbered = 1, 0, pick(0, 2) > 0
    for _ in range(pick(1, 14)):
        page += pick(0, 1)
        kind = pick(0, 9)
        label = f"Art. {article}" if numbered and article else None
        if kind == 0:
            article = 0 if pick(0, 1) else article
            blocks.append(heading(words(1, 4), page))
        elif kind == 1:
            blocks.append(block(" " * pick(0, 2), page, label))
        elif kind == 2:
            rows = [[words(1, 3), words(0, 2)]]
            pages = [page]
            for _ in range(pick(1, 8)):
                page += pick(0, 4) == 0
                pages.append(page)
                long = pick(0, 8) == 0
                rows.append([words(limit // 5, limit // 2) if long else words(1, 3), words(0, 2)])
            blocks.append(table(rows, pages, label))
        else:
            if numbered and kind < 6:
                article += 1
                label = f"Art. {article}"
            many = pick(0, 6) == 0
            blocks.append(block(words(limit // 6, limit // 2) if many else words(1, 25), page, label))
    return tuple(blocks)


def characters(text: str, page: int) -> list[tuple[str, int]]:
    return [(character, page) for character in squash(text)]


@pytest.mark.parametrize(("limit", "seeds"), [(30, 60), (120, 60), (LIMIT, 15)])
def test_random_documents_lose_nothing_and_respect_limit_pages_and_articles(limit: int, seeds: int) -> None:
    for seed in range(seeds):
        blocks = random_document(seed, limit)
        chunks = split(*blocks, limit=limit)

        expected: list[tuple[str, int]] = []
        # Dono de cada caractere: artigo e seção; os títulos acompanham o que abrem.
        owners: list[tuple[str | None, int] | None] = []
        section = 0
        for item in blocks:
            if item.kind == "heading":
                section += 1
            lines = (
                zip((" | ".join(row) for row in item.rows), item.row_pages, strict=True)
                if item.rows
                else [(item.text, item.page)]
            )
            for text, page in lines:
                expected += characters(text, page)
                owner = None if item.kind == "heading" else (item.article, section)
                owners += [owner] * len(squash(text))
        found = [
            (character, page, chunk)
            for chunk in chunks
            for part in chunk.parts
            if not part.repeated_header
            for character, page in characters(part.text, part.page)
        ]
        assert [(character, page) for character, page, _ in found] == expected, seed
        held: dict[str, set[tuple[str | None, int]]] = {}
        for owner, (_, _, chunk) in zip(owners, found, strict=True):
            if owner:
                assert owner[0] == chunk.article, seed
                held.setdefault(chunk.id, set()).add(owner)
        assert all(len(mixed) == 1 for mixed in held.values()), seed
        for chunk in chunks:
            assert chunk.text.strip() and len(chunk.text) <= limit, seed
            assert chunk.pages == tuple(
                sorted({part.page for part in chunk.parts if not part.repeated_header})
            ), seed

        everything = re.sub(r"[^\S\x00]+", " ", "\x00".join(chunk.text for chunk in chunks))
        for item in blocks:
            for row in item.rows:
                text = re.sub(r"\s+", " ", " | ".join(row)).strip()
                if len(text) <= limit:
                    assert text in everything, (seed, text)


# Do PDF ao trecho


def printed(*items: tuple[str, str] | list[list[str]]) -> Document:
    """Uma folha com parágrafos ("title", "heading" ou "text") e tabelas, um abaixo do outro."""

    def draw(canvas: Canvas) -> None:
        top = 60.0
        for item in items:
            if isinstance(item, list):
                style = ParagraphStyle("cell", fontName="Helvetica", fontSize=8, leading=9)
                cells = [[Paragraph(cell, style) for cell in row] for row in item]
                grid = TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)])
                drawn = Table(cells, colWidths=[380, 80], style=grid)
                _, height = drawn.wrapOn(canvas, 460, HEIGHT)
                drawn.drawOn(canvas, 70, HEIGHT - top - height)
                top += height + 24
                continue
            kind, text = item
            font = "Helvetica" if kind == "text" else "Helvetica-Bold"
            size = 15 if kind == "title" else 11
            canvas.setFont(font, size)
            for line in textwrap.wrap(text, 55 if kind == "title" else 75):
                canvas.drawString(70, HEIGHT - top - size, line)
                top += size + 2
            top += 18

    return read_pdf(make_pdf(draw))


def chunks_of(document: Document) -> tuple[Chunk, ...]:
    return split_document(document, SOURCE, LIMIT).chunks


def paths(*items: tuple[str, str]) -> dict[str | None, tuple[str, ...]]:
    return {chunk.article: chunk.section for chunk in chunks_of(printed(*items)) if chunk.article}


CHAPTER = "CAPÍTULO III \u2013 DA ADMINISTRAÇÃO"


def article(number: int) -> tuple[str, str]:
    return "text", f"Art. {number}. Texto do artigo {number}."


def test_a_new_section_keeps_the_chapter() -> None:
    assert paths(
        ("heading", CHAPTER),
        ("heading", "Seção I \u2013 Do síndico"),
        article(10),
        ("heading", "Seção II \u2013 Do conselho"),
        article(11),
        article(12),
    ) == {
        "Art. 10": (CHAPTER, "Seção I \u2013 Do síndico"),
        "Art. 11": (CHAPTER, "Seção II \u2013 Do conselho"),
        "Art. 12": (CHAPTER, "Seção II \u2013 Do conselho"),
    }


def test_a_new_chapter_ends_the_section_of_the_previous_one() -> None:
    assert paths(
        ("heading", "CAPÍTULO I"),
        ("heading", "Seção I"),
        article(1),
        ("heading", "CAPÍTULO II"),
        article(2),
    ) == {"Art. 1": ("CAPÍTULO I", "Seção I"), "Art. 2": ("CAPÍTULO II",)}


def test_bold_article_titles_keep_the_chapter() -> None:
    assert paths(
        ("heading", CHAPTER),
        ("heading", "Art. 1º Da piscina"),
        ("text", "A piscina abre cedo."),
        ("heading", "Art. 2º Da garagem"),
        ("text", "A garagem tem vagas."),
    ) == {"Art. 1º": (CHAPTER, "Art. 1º Da piscina"), "Art. 2º": (CHAPTER, "Art. 2º Da garagem")}


def test_a_bold_article_title_leaves_the_path_at_the_next_article() -> None:
    assert paths(
        ("heading", CHAPTER),
        ("heading", "Art. 1º Da piscina"),
        ("text", "A piscina abre cedo."),
        ("text", "Art. 2º A garagem tem 48 vagas."),
        ("text", "Art. 3º O salão fecha tarde."),
    ) == {"Art. 1º": (CHAPTER, "Art. 1º Da piscina"), "Art. 2º": (CHAPTER,), "Art. 3º": (CHAPTER,)}


def test_two_headings_in_a_row_of_the_same_level_do_not_nest() -> None:
    headings = ("heading", "CAPÍTULO I"), ("heading", "DO USO"), ("heading", "CAPÍTULO II")
    assert paths(*headings, article(1)) == {"Art. 1": ("CAPÍTULO II",)}


@pytest.mark.parametrize(
    "titles",
    [
        ("CAPÍTULO III", "DA ADMINISTRAÇÃO", "Seção I", "Do síndico"),
        ("CAPÍTULO IV", "DAS ÁREAS COMUNS", "Piscina"),
        ("REGRAS DE USO", "CAPÍTULO I"),
        ("TÍTULO I", "CAPÍTULO I", "Seção I", "Subseção I"),
        ("ANEXO I", "TABELA DE MULTAS"),
    ],
)
def test_headings_in_a_row_are_all_in_the_path(titles: tuple[str, ...]) -> None:
    headings = [("heading", title) for title in titles]
    assert paths(*headings, article(1), article(2)) == {"Art. 1": titles, "Art. 2": titles}


@pytest.mark.parametrize(
    ("titles", "expected"),
    [
        (("Bloco A", "Bloco B"), ("Bloco B",)),
        (("ANEXO A", "ANEXO B"), ("ANEXO B",)),
        (("Seção A", "Seção B"), ("Seção B",)),
        (("1-Contas", "2-Eleição do síndico"), ("2-Eleição do síndico",)),
        (("I-Contas", "II-Eleição"), ("II-Eleição",)),
        (("1: Contas", "2: Eleição"), ("2: Eleição",)),
        (("Assunto nº 1 \u2013 Contas", "Assunto nº 2 \u2013 Eleição"), ("Assunto nº 2 \u2013 Eleição",)),
        (("Item nº 1", "Item nº 2"), ("Item nº 2",)),
        (("Bloco A", "Bloco B", "Bloco C"), ("Bloco C",)),
        (("Bloco A", "Bloco C"), ("Bloco C",)),
        (("Bloco C", "Bloco D"), ("Bloco D",)),
        (("Bloco K", "Bloco L"), ("Bloco L",)),
        (("Bloco L", "Bloco M"), ("Bloco M",)),
        (("Bloco B \u2013 Obras", "Bloco C \u2013 Pintura"), ("Bloco C \u2013 Pintura",)),
        (
            ("CAPÍTULO I \u2013 OBRAS", "Bloco B", "Bloco C"),
            ("CAPÍTULO I \u2013 OBRAS", "Bloco C"),
        ),
        (("Bloco C", "Piscina"), ("Piscina",)),
        (("ANEXO B", "ANEXO C"), ("ANEXO C",)),
        (("Torre B", "Torre C"), ("Torre C",)),
        (("Seção B", "Seção C"), ("Seção C",)),
        (("ANEXO K", "ANEXO L"), ("ANEXO L",)),
        (("Torre K", "Torre L"), ("Torre L",)),
        (("Seção K", "Seção L"), ("Seção L",)),
        (("Professores", "Patinetes"), ("Patinetes",)),
        (("REGRAS DE USO", "Piscina"), ("Piscina",)),
        (("CAPÍTULO I \u2013 A", "Bloco A", "Bloco B"), ("CAPÍTULO I \u2013 A", "Bloco B")),
        (("1. Contas", "Balanço", "Fundo"), ("1. Contas", "Fundo")),
        (("Bloco A", "1. Contas", "Bloco B"), ("Bloco B",)),
        (("Avisos", "CAPÍTULO I \u2013 A", "Bloco B"), ("CAPÍTULO I \u2013 A", "Bloco B")),
    ],
)
def test_of_unnumbered_headings_in_a_row_only_the_closest_stays(
    titles: tuple[str, ...], expected: tuple[str, ...]
) -> None:
    headings = [("heading", title) for title in titles]
    assert sections(*headings, text("Texto.")) == [expected]


def test_a_numbered_title_does_not_stay_above_the_next_number() -> None:
    headings = ("heading", "1. Piscina"), ("heading", "2. Garagem")
    assert paths(*headings, article(1)) == {"Art. 1": ("2. Garagem",)}


@pytest.mark.parametrize("title", ["CIVIL", "PERFIL DO MORADOR", "CANIL"])
def test_a_word_ending_in_roman_letters_is_not_a_numbered_title(title: str) -> None:
    assert not WORD_NUMBER.match(title)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("ANEXO I", "ANEXO II"),
        ("Capítulo IV", "Capítulo V"),
        ("Título XL", "Título XLI"),
        ("Seção CI", "Seção CII"),
    ],
)
def test_roman_numbers_after_a_word_are_still_read(first: str, second: str) -> None:
    assert WORD_NUMBER.match(first)
    assert sections(("heading", first), ("heading", second), text("Texto.")) == [(second,)]
    if not first.startswith("ANEXO"):
        assert NAMED_HEADING.match(first)


SIBLINGS = [
    ("a) Professores", "b) Patinetes"),
    ("II) Eleição do síndico", "III) Assuntos gerais"),
    ("I. Contas", "II. Eleição"),
    ("1) Contas", "2) Eleição"),
    ("1 - Contas", "2 \u2013 Eleição"),
    ("1. Contas", "2. Eleição"),
    ("a - Contas", "b. Eleição"),
    ("(a) Contas", "(b) Eleição"),
    ("c) Contas", "d) Eleição"),
    ("h) Contas", "i) Eleição"),
    ("iv) Contas", "v) Eleição"),
    ("Item 1 \u2013 Contas", "Item 2 \u2013 Eleição"),
    ("ANEXO I", "ANEXO II"),
    ("CLÁUSULA PRIMEIRA", "CLÁUSULA SEGUNDA"),
    ("1. Contas", "2) Eleição"),
    ("2.1. Contas", "2.2. Eleição"),
    ("2.1. Contas", "3. Eleição"),
    ("1º) Contas", "2º) Eleição"),
    ("1.º Contas", "2.º Eleição"),
    ("§ 1º Contas", "§ 2º Eleição"),
]


@pytest.mark.parametrize(("first", "second"), SIBLINGS)
def test_a_numbered_title_does_not_stay_above_its_sibling(first: str, second: str) -> None:
    order = ("heading", "ORDEM DO DIA")
    after = sections(order, ("heading", first), ("heading", second), text("Texto."))
    # "2.1." é lido como artigo, e o título acima dele sai do caminho.
    expected = (second,) if re.match(r"\d+\.\d", first) else ("ORDEM DO DIA", second)
    assert after[-1] == expected
    with_subtitle = sections(("heading", first), ("heading", "Balanço"), ("heading", second), text("Texto."))
    assert with_subtitle[-1] == (second,)


@pytest.mark.parametrize(
    "titles",
    [
        ("a) Um", "b) Dois", "c) Três"),
        ("II) Um", "III) Dois", "IV) Três"),
        ("I. Um", "II. Dois", "III. Três"),
        ("1) Um", "2) Dois", "3) Três"),
        ("1 - Um", "2 - Dois", "3 - Três"),
    ],
)
def test_three_siblings_leave_only_the_last(titles: tuple[str, str, str]) -> None:
    first, second, third = titles
    headings = [("heading", title) for title in (first, "Balanço", second, "Resumo", third)]
    assert sections(*headings, text("Texto.")) == [(third,)]


@pytest.mark.parametrize(
    "titles",
    [
        ("1. Contas", "a) Balanço"),
        ("II) Eleição", "a) Candidatos"),
        ("a) Contas", "1) Balanço"),
        ("2. Garagem", "2.1. Vagas"),
        ("1. Contas", "a) Balanço", "Resumo"),
    ],
)
def test_nested_numberings_without_text_between_them_stay_complete(titles: tuple[str, ...]) -> None:
    headings = [("heading", title) for title in titles]
    assert sections(*headings, text("Texto.")) == [titles]


def test_a_nested_sibling_keeps_the_level_above() -> None:
    headings = [("heading", title) for title in ("1. Contas", "a) Balanço", "b) Fundo")]
    assert sections(*headings, text("Texto.")) == [("1. Contas", "b) Fundo")]


def test_an_item_of_a_closed_list_does_not_stay_above_the_next_outer_item() -> None:
    result = sections(
        ("heading", "(a) Contas"),
        ("heading", "Item 1"),
        text("Um."),
        ("heading", "Item 2"),
        ("heading", "(b) Obras"),
        text("Dois."),
    )
    assert result[-1] == ("(b) Obras",)


def test_a_topic_without_text_does_not_stay_above_the_next_chapter() -> None:
    assert paths(
        ("heading", "CAPÍTULO I \u2013 A"),
        article(1),
        ("heading", "Piscina"),
        ("heading", "CAPÍTULO II \u2013 B"),
        article(2),
    ) == {"Art. 1": ("CAPÍTULO I \u2013 A",), "Art. 2": ("CAPÍTULO II \u2013 B",)}


def test_a_numbered_title_stays_over_its_own_items() -> None:
    headings = ("heading", "2. Garagem"), ("heading", "2.1. Vagas")
    assert paths(*headings, *items("2.1", "2.2")) == {
        "2.1": ("2. Garagem", "2.1. Vagas"),
        "2.2": ("2. Garagem",),
    }


def test_a_new_section_drops_the_subtitle_of_the_previous_one_and_keeps_the_chapters() -> None:
    chapter = ("CAPÍTULO III", "DA ADMINISTRAÇÃO")
    assert paths(
        *(("heading", title) for title in (*chapter, "Seção I", "Do síndico")),
        article(10),
        ("heading", "Seção II"),
        ("heading", "Do conselho"),
        article(11),
        ("heading", "CAPÍTULO IV"),
        ("heading", "DAS DESPESAS"),
        article(12),
    ) == {
        "Art. 10": (*chapter, "Seção I", "Do síndico"),
        "Art. 11": (*chapter, "Seção II", "Do conselho"),
        "Art. 12": ("CAPÍTULO IV", "DAS DESPESAS"),
    }


def test_a_new_chapter_keeps_the_title_above_it() -> None:
    assert paths(
        ("heading", "TÍTULO I"),
        ("heading", "CAPÍTULO I"),
        ("heading", "Seção I"),
        article(1),
        ("heading", "CAPÍTULO II"),
        article(2),
    ) == {"Art. 1": ("TÍTULO I", "CAPÍTULO I", "Seção I"), "Art. 2": ("TÍTULO I", "CAPÍTULO II")}


@pytest.mark.parametrize(
    "chapter", ["CAPÍTULO PRIMEIRO", "CAPÍTULO SEGUNDO", "CAPÍTULO DÉCIMO PRIMEIRO", "Capítulo Único"]
)
def test_a_spelled_out_number_names_the_level(chapter: str) -> None:
    assert paths(
        ("heading", chapter),
        ("heading", "SEÇÃO PRIMEIRA"),
        article(1),
        ("heading", "SEÇÃO SEGUNDA"),
        article(2),
    ) == {"Art. 1": (chapter, "SEÇÃO PRIMEIRA"), "Art. 2": (chapter, "SEÇÃO SEGUNDA")}


def test_a_word_made_of_roman_letters_is_not_a_level() -> None:
    assert paths(("heading", "CAPÍTULO I"), article(1), ("heading", "Título civil"), article(2))[
        "Art. 2"
    ] == ("Título civil",)


def test_an_unnumbered_heading_after_text_drops_the_chapter_even_with_a_subtitle_before() -> None:
    assert paths(
        ("heading", "CAPÍTULO IV"),
        ("heading", "Piscina"),
        article(1),
        ("heading", "Churrasqueira"),
        article(2),
    ) == {"Art. 1": ("CAPÍTULO IV", "Piscina"), "Art. 2": ("Churrasqueira",)}


def test_the_subtitle_of_a_chapter_stays_under_it() -> None:
    assert paths(("heading", "CAPÍTULO I"), ("heading", "DO CONDOMÍNIO"), article(1)) == {
        "Art. 1": ("CAPÍTULO I", "DO CONDOMÍNIO")
    }


def test_an_unnumbered_heading_after_articles_does_not_inherit_a_chapter() -> None:
    assert paths(("heading", CHAPTER), article(1), ("heading", "Disposições finais"), article(2)) == {
        "Art. 1": (CHAPTER,),
        "Art. 2": ("Disposições finais",),
    }


def test_the_closing_is_not_under_the_last_clause() -> None:
    clause = heading("Cláusula 8 \u2013 Foro", article="Cláusula 8")
    closing = block("Cidade, 1º de maio de 2026.")
    chunks = split(heading("CAPÍTULO I"), clause, block("8.1. Foro local.", article="8.1"), closing)
    assert [chunk.section for chunk in chunks] == [
        ("CAPÍTULO I", "Cláusula 8 \u2013 Foro"),
        ("CAPÍTULO I",),
    ]


def test_without_chapters_each_heading_replaces_the_previous_one() -> None:
    assert paths(("heading", "1. Piscina"), article(1), ("heading", "2. Garagem"), article(2)) == {
        "Art. 1": ("1. Piscina",),
        "Art. 2": ("2. Garagem",),
    }


ENUMERATION = ", ".join(f"o serviço de número {number}" for number in range(85))


# Parte dos caminhos sorteados que pode sair incompleta.
CEILING = 0.55
LABELS = [
    "Art. 12.",
    "ARTIGO 12.",
    "Art. 12. § 1º.",
    "1.1.",
    "12.",
    "§ 2º.",
    "Parágrafo único.",
    "PARÁGRAFO ÚNICO.",
    "PARÁGRAFO DÉCIMO SEGUNDO.",
    "CLÁUSULA TERCEIRA.",
    "CLÁUSULA DÉCIMA SEGUNDA. PARÁGRAFO ÚNICO.",
    "II.",
    "XIV.",
    "ITEM 3.",
    "Art. 5. Das multas.",
]


@pytest.mark.parametrize("before", [(), (("heading", "1. Piscina"),)])
@pytest.mark.parametrize("label", LABELS)
def test_the_label_stays_with_a_first_sentence_longer_than_the_limit(
    label: str, before: tuple[tuple[str, str], ...]
) -> None:
    text = f"{label} O síndico poderá contratar {ENUMERATION}."
    assert len(text) > LIMIT
    chunks = chunks_of(printed(*before, ("text", text)))
    assert len(chunks) == 2
    opening = "".join(f"{title}\n" for _, title in before)
    assert chunks[0].text.startswith(f"{opening}{label} O síndico")
    assert len(chunks[0].text) > LIMIT - 100


def test_a_numbered_heading_is_not_cut_before_a_long_sentence() -> None:
    text = f"O uso inclui {ENUMERATION[:1980]}."
    assert len(text) <= LIMIT < len(f"1. Piscina\n{text}")
    chunks = chunks_of(printed(("heading", "1. Piscina"), ("text", text)))
    assert chunks[0].text.startswith("1. Piscina")
    assert chunks[0].text.split()[:2] == ["1.", "Piscina"]
    assert all(len(chunk.text) > 2 for chunk in chunks)


def test_a_numbered_heading_is_not_cut_before_a_table_with_a_long_row() -> None:
    row = [ENUMERATION[:1990], "1"]
    document = printed(("heading", "3. Orçamento previsto"), [["Item", "Valor"], row])
    chunks = chunks_of(document)
    assert chunks[0].text == "3. Orçamento previsto\nItem | Valor"
    assert len(chunks) == 2


def test_a_heading_that_fits_is_not_cut_inside() -> None:
    title = "Regras. Da Piscina"
    chunks = split(heading("Uso das áreas"), heading(title), block("Texto."), limit=25)
    assert any(title in chunk.text for chunk in chunks)


def test_a_sentence_that_really_ends_in_a_number_can_be_cut_there() -> None:
    chunks = split(block("Pague até o dia 12. O síndico confere depois."), limit=30)
    assert [chunk.text for chunk in chunks] == ["Pague até o dia 12.", "O síndico confere depois."]


def test_a_short_sentence_after_a_long_start_can_end_a_chunk() -> None:
    first = "Esta primeira frase tem tamanho bastante para fazer sentido sozinha."
    chunks = split(block(f"{first} O resto vem depois {'e depois ' * 250}."))
    assert chunks[0].text == first


def test_a_number_at_the_page_turn_can_end_the_sentence() -> None:
    chunks = split(block("Pague a cota todo mês até o dia", 1), block("12. O síndico confere.", 2), limit=45)
    assert chunks[-1].text == "O síndico confere."


def test_a_citation_at_the_page_turn_stays_in_the_sentence() -> None:
    [chunk] = split(block("Art. 3. Vale o que diz o", 1), block("§ 2º do artigo anterior.", 2))
    assert chunk.text == "Art. 3. Vale o que diz o § 2º do artigo anterior."


def test_ltda_does_not_end_a_sentence() -> None:
    chunks = split(block("Texto curto. A empresa Alfa Ltda. Rua X."), limit=34)
    assert chunks[0].text == "Texto curto."


def test_list_items_over_two_pages_stay_on_their_own_lines() -> None:
    [chunk] = split(block("\u2013 Bloco A", 1), block("\u2013 Bloco B", 2))
    assert chunk.text == "\u2013 Bloco A\n\u2013 Bloco B"


# Só o título que certamente contém o trecho

PRICE, TERM, COURT = "Cláusula 1 \u2013 Preço", "Cláusula 2 \u2013 Prazo", "Cláusula 3 \u2013 Foro"


def items(*numbers: str) -> list[tuple[str, str]]:
    return [("text", f"{number}. Texto do item {number}.") for number in numbers]


def test_a_subtitle_inside_a_clause_does_not_reach_the_next_clauses() -> None:
    assert paths(
        ("heading", "CAPÍTULO I"),
        ("heading", PRICE),
        *items("1.1"),
        ("heading", "Reajuste"),
        *items("1.2"),
        ("heading", TERM),
        *items("2.1"),
        ("heading", COURT),
        *items("3.1"),
    ) == {"1.1": ("CAPÍTULO I", PRICE), "1.2": ("Reajuste",), "2.1": (TERM,), "3.1": (COURT,)}


@pytest.mark.parametrize("kind", ["heading", "text"])
def test_a_subtitle_does_not_reach_clauses_written_as_text(kind: str) -> None:
    result = paths(
        (kind, "Cláusula 1. O preço é fixo."),
        ("heading", "Reajuste"),
        ("text", "O reajuste é anual."),
        ("text", "Cláusula 2. O prazo é de um ano."),
        ("text", "Cláusula 3. O foro é o da cidade."),
    )
    assert result["Cláusula 2"] == result["Cláusula 3"] == ()


@pytest.mark.parametrize("separate", ["heading", "text"])
@pytest.mark.parametrize(
    ("first", "second", "third"),
    [("Cláusula 1", "Cláusula 2", "Cláusula 3"), ("Art. 1º", "Art. 2º", "Art. 3º")],
)
def test_a_number_alone_on_its_line_joins_the_subject_below(
    first: str, second: str, third: str, separate: str
) -> None:
    items: list[tuple[str, str]] = [("heading", "CAPÍTULO I")]
    for label, subject in ((first, "Do preço"), (second, "Do prazo"), (third, "Do foro")):
        items += [(separate, label), ("heading", subject), ("text", f"Vale o que segue sobre {subject}.")]
    chunks = chunks_of(printed(*items))
    assert [(chunk.article, chunk.section[-1]) for chunk in chunks] == [
        (first, "Do preço"),
        (second, "Do prazo"),
        (third, "Do foro"),
    ]
    assert all(chunk.section[0] == "CAPÍTULO I" for chunk in chunks)
    assert all("Vale o que segue" in chunk.text for chunk in chunks)
    assert [chunk.section[1:-1] for chunk in chunks] == [(first,), (second,), (third,)]


def test_a_number_alone_followed_by_a_chapter_does_not_name_it() -> None:
    result = chunks_of(printed(("heading", "Art. 1º"), ("heading", "CAPÍTULO II"), article(2)))
    assert [(chunk.article, chunk.section) for chunk in result][-1] == ("Art. 2", ("CAPÍTULO II",))


def test_only_the_line_right_below_a_chapter_is_its_subject() -> None:
    assert paths(
        ("heading", "CAPÍTULO I"),
        ("heading", "DO USO"),
        ("heading", "Piscina"),
        article(1),
        ("heading", "Seção I"),
        article(2),
    ) == {"Art. 1": ("CAPÍTULO I", "DO USO", "Piscina"), "Art. 2": ("CAPÍTULO I", "DO USO", "Seção I")}


def test_a_section_with_an_introduction_keeps_its_article() -> None:
    assert paths(("heading", "3. Recarga"), ("text", "Foi aprovado incluir:"), article(19)) == {
        "Art. 19": ("3. Recarga",)
    }


# Até onde vai um título solto


def sections(*items: tuple[str, str]) -> list[tuple[str, ...]]:
    return [chunk.section for chunk in chunks_of(printed(*items))]


def text(value: str) -> tuple[str, str]:
    return "text", value


@pytest.mark.parametrize("title", ["DAS PARTES", "1. Das partes"])
def test_a_section_with_its_own_text_does_not_reach_the_clause_titles(title: str) -> None:
    clauses = (PRICE, TERM, COURT)
    items: list[tuple[str, str]] = [("heading", title), text("Contratante: o condomínio.")]
    for clause in clauses:
        items += [("heading", clause), text("Vale o que segue.")]
    assert sections(*items) == [(title,), *((clause,) for clause in clauses)]


def test_a_section_with_its_own_text_does_not_reach_article_titles() -> None:
    assert sections(
        ("heading", "Apresentação"),
        text("Este regimento vale para todos."),
        ("heading", "Art. 1º Da piscina"),
        text("Abre cedo."),
        ("heading", "Art. 2º Da garagem"),
        text("Tem vagas."),
    ) == [("Apresentação",), ("Art. 1º Da piscina",), ("Art. 2º Da garagem",)]


@pytest.mark.parametrize("inner", [(), ("1.1. Um item.",)])
def test_a_section_with_its_own_text_does_not_reach_clauses_written_as_text(inner: tuple[str, ...]) -> None:
    result = chunks_of(
        printed(
            ("heading", "DAS PARTES"),
            text("Contratante: o condomínio."),
            text("Cláusula 1. O objeto é a limpeza."),
            *(text(item) for item in inner),
            text("Cláusula 2. O prazo é de um ano."),
        )
    )
    assert [chunk.section for chunk in result] == [("DAS PARTES",), *([()] * (len(result) - 1))]


NAMED = "CAPÍTULO V \u2013 DA ADMINISTRAÇÃO"


def test_a_topic_under_a_named_chapter_ends_at_the_next_section() -> None:
    assert paths(
        ("heading", NAMED),
        ("heading", "Disposições gerais"),
        article(10),
        ("heading", "Seção I \u2013 Do síndico"),
        article(11),
        ("heading", "Seção II \u2013 Do conselho"),
        article(12),
    ) == {
        "Art. 10": (NAMED, "Disposições gerais"),
        "Art. 11": (NAMED, "Seção I \u2013 Do síndico"),
        "Art. 12": (NAMED, "Seção II \u2013 Do conselho"),
    }


def test_a_topic_under_a_named_chapter_ends_at_an_article_title() -> None:
    assert paths(
        ("heading", NAMED),
        ("heading", "Piscina"),
        article(10),
        ("heading", "Art. 11. Da garagem"),
        text("Tem vagas."),
    ) == {"Art. 10": (NAMED, "Piscina"), "Art. 11": (NAMED, "Art. 11. Da garagem")}


def test_a_topic_with_text_under_a_named_chapter_does_not_reach_a_clause() -> None:
    chapter = "CAPÍTULO I \u2013 DO CONTRATO"
    assert sections(
        ("heading", chapter),
        ("heading", "Reajuste"),
        text("O reajuste é anual."),
        ("heading", "Cláusula 1 \u2013 Prazo"),
        *items("1.1"),
    ) == [(chapter, "Reajuste"), (chapter, "Cláusula 1 \u2013 Prazo")]


def test_a_title_right_above_an_article_covers_the_ones_that_follow_it() -> None:
    assert paths(article(5), ("heading", "Das multas"), article(6), article(7)) == {
        "Art. 5": (),
        "Art. 6": ("Das multas",),
        "Art. 7": ("Das multas",),
    }


def test_a_subtitle_with_text_inside_an_article_ends_there() -> None:
    assert [
        chunk.section
        for chunk in chunks_of(
            printed(article(5), ("heading", "Das multas"), text("São de um salário."), article(6))
        )
    ] == [(), ("Das multas",), ()]


def test_two_titles_below_a_number_alone_keep_the_article() -> None:
    [chunk] = chunks_of(
        printed(
            ("heading", "Cláusula 2"),
            ("heading", "Da garagem"),
            ("heading", "Das vagas"),
            text("Uma por unidade."),
        )
    )
    assert (chunk.article, chunk.section) == ("Cláusula 2", ("Cláusula 2", "Da garagem", "Das vagas"))


@pytest.mark.parametrize("title", ["b) Professores", "II) Patinetes", "Item 2 \u2013 Reservas", "3. Recarga"])
def test_an_agenda_item_with_an_introduction_keeps_its_article(title: str) -> None:
    assert paths(("heading", title), text("Foi aprovado incluir:"), article(19)) == {"Art. 19": (title,)}


@pytest.mark.parametrize("title", ["b) Professores", "1. Das partes"])
def test_an_enumerated_title_with_text_does_not_reach_a_clause_title(title: str) -> None:
    assert sections(("heading", title), text("Texto."), ("heading", PRICE), text("Vale.")) == [
        (title,),
        (PRICE,),
    ]


def test_a_numbered_part_is_a_level() -> None:
    assert paths(("heading", "PARTE 1 \u2013 USO"), article(1), article(2), ("heading", "PARTE 2")) == {
        "Art. 1": ("PARTE 1 \u2013 USO",),
        "Art. 2": ("PARTE 1 \u2013 USO",),
    }


# Todas as sequências curtas de títulos, conferidas por uma regra à parte da divisão

# Forma: nome do título, nível nomeado, famílias de numeração, número e artigo que o leitor lhe daria.
Title = tuple[str, int | None, frozenset[str], tuple[int, ...], str | None]
NUMBER, LETTER, ROMAN, ARTICLE_TITLE = (frozenset([name]) for name in ("número", "letra", "romano", "artigo"))
NONE: frozenset[str] = frozenset()
FORMS: list[Title] = [
    ("CAPÍTULO {r}", 1, NONE, (), None),
    ("CAPÍTULO {r} \u2013 DO USO", 1, NONE, (), None),
    ("Seção {r}", 2, NONE, (), None),
    ("Tema {w}", None, NONE, (), None),
    ("1. Um {w}", None, NUMBER, (1,), None),
    ("2) Dois {w}", None, NUMBER, (2,), None),
    ("2.1. Item {w}", None, NUMBER, (2, 1), "2.1"),
    ("3 - Três {w}", None, NUMBER, (3,), None),
    ("a) Alfa {w}", None, LETTER, (), None),
    ("i) Iota {w}", None, LETTER | ROMAN, (), None),
    ("II) Romano {w}", None, ROMAN, (), None),
    ("Art. {n}. Título", None, ARTICLE_TITLE, (0,), "Art. {n}"),
]


def closes(later: int, at: int, titles: list[Title], text_after: list[bool], subjects: set[int]) -> bool:
    """Diz se o título `later` encerra o título `at` ou deixa em dúvida se ele o contém."""
    _, level, family, number, _ = titles[at]
    _, new_level, new_family, new_number, _ = titles[later]
    if at in subjects:
        level = titles[at - 1][1]
    if level is not None:
        return new_level is not None and new_level <= level
    # Sem número nem nível, nada diz qual dos dois contém o outro.
    if not family and new_level is None and not new_family and later not in subjects:
        return True
    contained = bool(number) and len(new_number) > len(number) and new_number[: len(number)] == number
    if family & new_family and not contained:
        return True
    text_between = any(text_after[at:later])
    if new_level is not None:
        return text_between or any(text_after[:at])
    return text_between and not contained


def wrong_titles(titles: list[Title], text_after: list[bool], path: list[int]) -> list[int]:
    subjects = {
        at
        for at in range(1, len(titles))
        if titles[at][1] is None
        and not titles[at][2]
        and titles[at - 1][1] is not None
        and "\u2013" not in titles[at - 1][0]
        and not text_after[at - 1]
    }

    def siblings_close(later: int, at: int) -> bool:
        """Um irmão encerra; a numeração recomeça dentro de cada nível nomeado."""
        same_level = all(titles[between][1] is None for between in range(at, later + 1))
        return (
            bool(titles[at][2] & titles[later][2])
            and same_level
            and closes(later, at, titles, text_after, subjects)
        )

    def still_open(above: int, at: int) -> bool:
        return not any(
            siblings_close(new, higher)
            for higher in range(above + 1)
            if higher == above or still_open(higher, above)
            for new in range(above + 1, at + 1)
        )

    def opens_group_after_text(at: int) -> bool:
        """Título solto de um grupo que começou depois de um texto: está logo acima do que vem."""
        while at and not text_after[at - 1] and titles[at - 1][1] is None and not titles[at - 1][2]:
            at -= 1
        return at > 0 and text_after[at - 1]

    wrong: list[int] = []
    for at in path:
        later = range(at + 1, len(titles))
        loose = titles[at][1] is None and not titles[at][2]
        # Quem está abaixo de um título encerrado por um irmão sai com ele.
        under_closed = titles[at][1] is None and any(
            siblings_close(new, above)
            for above in range(at)
            if still_open(above, at)
            for new in later
            if not (titles[new][4] and loose and opens_group_after_text(at))
        )
        if under_closed or any(closes(new, at, titles, text_after, subjects) for new in later):
            wrong.append(at)
    return wrong


def build_sequence(
    forms: Sequence[Title], text_after: Sequence[bool], last_is_article: bool
) -> tuple[list[Block], list[Title]]:
    blocks: list[Block] = []
    titles: list[Title] = []
    article_number: str | None = None
    for at, (name, level, family, number, label) in enumerate(forms):
        values = {"r": ("I", "II", "III", "IV")[at], "w": "abcd"[at], "n": at + 1}
        label = label.format(**values) if label else None
        # O artigo de número n contém o item "n.x".
        number = (at + 1,) if number == (0,) else number
        titles.append((name.format(**values), level, family, number, label))
        blocks.append(heading(titles[-1][0], article=label))
        article_number = label
        if at < len(forms) - 1 and text_after[at]:
            blocks.append(block("Texto.", article=article_number))
    if last_is_article:
        blocks.append(block("Art. 90. Fim.", article="Art. 90"))
    else:
        blocks.append(block("Fim.", article=article_number))
    return blocks, titles


def check_sequences(forms: list[Title], size: int) -> list[tuple[list[str], list[str]]]:
    """Sequências em que o caminho do último texto traz um título já encerrado."""
    found: list[tuple[list[str], list[str]]] = []
    for chosen in itertools.product(forms, repeat=size):
        for gaps in itertools.product((False, True), repeat=size - 1):
            for last_is_article in (False, True):
                blocks, titles = build_sequence(chosen, gaps, last_is_article)
                section = split(*blocks)[-1].section
                names = [title[0] for title in titles]
                path = [names.index(name) for name in section]
                if wrong_titles(titles, [*gaps, False], path):
                    shown = [
                        n + (" + texto" if t else "") for n, t in zip(names, [*gaps, False], strict=True)
                    ]
                    found.append((shown, list(section)))
    return found


@pytest.mark.parametrize("size", [2, 3])
def test_no_short_sequence_of_titles_leaves_a_closed_title_in_the_path(size: int) -> None:
    found = check_sequences(FORMS, size)
    assert not found, (len(found), found[:5])


# Caminho esperado em documentos sorteados


def random_chapters(seed: int, limit: int) -> tuple[list[Block], dict[str, tuple[str, ...]]]:
    """Documento com vários níveis de título e o caminho certo de cada artigo."""
    source = draws(seed)
    blocks: list[Block] = []
    expected: dict[str, tuple[str, ...]] = {}

    def chance(of: int) -> bool:
        return next(source) % of == 0

    # Títulos que ainda não receberam texto: o próximo título fica no mesmo grupo.
    waiting: list[str] = []

    def titles(*names: str) -> tuple[str, ...]:
        blocks.extend(heading(name) for name in names)
        waiting.extend(names)
        return names

    def articles(path: tuple[str, ...], topics: tuple[str, ...] = ()) -> None:
        """`topics` são os títulos soltos: acabam no primeiro título que abrir depois de um texto."""
        waiting.clear()
        for at in range(1 + next(source) % 3):
            number = len(expected) + 1
            label, article = f"Art. {number}.", f"Art. {number}"
            text = "palavra " * (limit // 4 if chance(4) else 3)
            if chance(3):
                topics = () if at else topics
                title = f"{label} Do tema {number}"
                blocks.extend([heading(title, article=article), block(f"{text}fim.", article=article)])
                expected[article] = (*path, *topics, title)
            else:
                blocks.append(block(f"{label} O {text}fim.", article=article))
                expected[article] = (*path, *topics)
            if chance(3):
                extra = LABELS[next(source) % len(LABELS)]
                long = "palavra " * (limit // 4)
                blocks.append(block(f"{extra} O {long}fim.", article=article))

    chapters = not chance(4)
    for chapter in range(1, 2 + next(source) % 3):
        path: tuple[str, ...] = ()
        if chapters:
            subtitle = (f"DO ASSUNTO {chapter}",) if chance(2) else ()
            path = titles(f"CAPÍTULO {chapter}", *subtitle)
        # Sem capítulo, um artigo sem título antes continuaria na seção anterior.
        if chance(2) and (chapters or chapter == 1):
            articles(path)
        for section in range(1, 1 + next(source) % 3):
            subtitle = (f"Do ponto {section}",) if chance(2) else ()
            opened = titles(f"Seção {section}", *subtitle)
            # Logo depois do capítulo, a seção está no mesmo grupo de títulos.
            articles((*path, *opened))
        if chance(3):
            extra_title = (f"Regras {chapter}",) if chance(2) else ()
            before = tuple(waiting)
            opened = titles(f"Disposições {chapter}", *extra_title)
            # Logo depois de outros títulos, os de cima continuam.
            # A linha logo abaixo de um capítulo ainda sem assunto é o assunto dele.
            named = 1 if len(before) == 1 and before[0].startswith("CAPÍTULO") else 0
            articles((*before, *opened[:named]), opened[named:])
    return blocks, expected


@pytest.mark.parametrize("limit", [240, LIMIT])
def test_random_documents_give_each_article_its_path(limit: int) -> None:
    for seed in range(60):
        blocks, expected = random_chapters(seed, limit)
        for chunk in split(*blocks, limit=limit):
            assert len(chunk.text) <= limit, seed
            assert not chunk.text.endswith(("Art.", *LABELS)), (seed, chunk.text)
            assert not re.fullmatch(r"(?s).*Art\. \d+\.", chunk.text), (seed, chunk.text)
            if chunk.article:
                assert chunk.section == expected[chunk.article], (seed, chunk.text)


def random_contract(seed: int, limit: int) -> tuple[list[Block], dict[str, tuple[str, ...]]]:
    """Documento sorteado e, para a marca de cada texto, os títulos que o contêm."""
    source = draws(seed)
    blocks: list[Block] = []
    truth: dict[str, tuple[str, ...]] = {}
    clauses = 0
    number = 0
    serial = 0

    def chance(of: int) -> bool:
        return next(source) % of == 0

    def title(name: str, article: str | None = None) -> str:
        blocks.append(heading(name, article=article))
        return name

    def unique(name: str) -> str:
        nonlocal serial
        serial += 1
        return f"{name} {'abcdefghij'[serial // 10]}{'abcdefghij'[serial % 10]}"

    def text(start: str, article: str | None, path: tuple[str, ...]) -> None:
        mark = f"m{len(truth):03}"
        truth[mark] = path
        long = "palavra " * (limit // 4 if chance(5) else 2)
        blocks.append(block(f"{start} O {long}{mark}.".lstrip(), article=article))

    def articles(path: tuple[str, ...], topics: tuple[str, ...] = (), section: tuple[str, ...] = ()) -> None:
        """`topics` são os títulos soltos: acabam no primeiro título que abrir depois de um texto."""
        nonlocal number
        for at in range(1 + next(source) % 3):
            number += 1
            label = f"Art. {number}."
            article = f"Art. {number}"
            form = next(source) % 4
            if form < 2 and at:
                topics = ()
            if form == 0:
                own = (title(unique(f"{label} Do tema"), article),)
                text("", article, (*path, *topics, *section, *own))
            elif form == 1:
                own = (title(label, article), title(unique("Do assunto"), article))
                text("", article, (*path, *topics, *section, *own))
            else:
                text(label, article, (*path, *topics, *section))

    def clause(path: tuple[str, ...]) -> None:
        nonlocal clauses
        clauses += 1
        label = f"Cláusula {clauses}"
        form = next(source) % 3
        if form == 0:
            path = (*path, title(unique(f"{label} \u2013"), label))
        elif form == 1:
            path = (*path, title(label, label), title(unique("Do objeto"), label))
        else:
            text(f"{label}.", label, path)
        for item in range(1, 2 + next(source) % 3):
            if chance(3):
                path = (*path[: len(path) if item == 1 else None], title(unique("Reajuste")))
            text(f"{clauses}.{item}.", f"{clauses}.{item}", path)

    chapters = not chance(4)
    for chapter in range(1, 2 + next(source) % 3):
        path: tuple[str, ...] = ()
        topics: tuple[str, ...] = ()
        if chapters:
            if chance(2):
                path = (title(unique(f"CAPÍTULO {chapter} \u2013 DO BLOCO")),)
            else:
                # A linha logo abaixo do rótulo é o assunto; sem ela, um tópico seria ambíguo.
                path = (title(f"CAPÍTULO {chapter}"), title(unique("DO LIVRO")))
        else:
            # Sem um título novo, o texto continuaria na seção anterior.
            topics = (title(unique("Grupo")),)
        if chance(3):
            opening = title(unique("Das partes"))
            text("", None, (*path, *topics, opening))
            topics = ()
        elif chance(3):
            topics = (*topics, title(unique("Disposições")))
            articles(path, topics)
            topics = ()
        kind = next(source) % 3
        for _ in range(1 + next(source) % 3):
            if kind == 0:
                clause((*path, *topics))
            elif kind == 1:
                if chance(2):
                    opened = title(unique("Seção 1"))
                    # Um título solto logo acima da seção vale só para o começo dela.
                    articles(path, () if path else topics, (opened,))
                else:
                    opened = title(unique("Parcial"))
                    articles(path, (*topics, opened))
            else:
                articles(path, (*topics, title(unique("Assunto"))))
            topics = ()
    return blocks, truth


NUMBERINGS = [
    ("{n}.", "número"),
    ("{n})", "número"),
    ("{n} -", "número"),
    ("Item {n} \u2013", "número"),
    ("{a})", "letra"),
    ("({a})", "letra"),
    ("{r})", "romano"),
    ("{r}.", "romano"),
    ("{r} \u2013", "romano"),
]


def random_agenda(seed: int) -> tuple[list[Block], dict[str, tuple[str, ...]]]:
    """Pauta com itens em qualquer numeração, com e sem texto, e subitens de outro tipo."""
    source = draws(seed)
    blocks: list[Block] = []
    truth: dict[str, tuple[str, ...]] = {}
    serial = 0

    def pick(count: int) -> int:
        return next(source) % count

    def title(numbering: str, at: int) -> str:
        nonlocal serial
        serial += 1
        start = numbering.format(n=at + 1, a="abcdefgh"[at], r=("I", "II", "III", "IV", "V", "VI")[at])
        name = f"{start} Assunto {'mnopqrstuw'[serial // 10]}{'mnopqrstuw'[serial % 10]}".lstrip()
        blocks.append(heading(name))
        return name

    def text(path: tuple[str, ...]) -> None:
        mark = f"m{len(truth):03}"
        truth[mark] = path
        blocks.append(block(f"Texto {mark}."))

    # Os títulos que contêm o próximo texto.
    open_path: tuple[str, ...] = ()
    outer, outer_family = NUMBERINGS[pick(len(NUMBERINGS))]
    inner_choices = [numbering for numbering, family in NUMBERINGS if family != outer_family]
    inner = inner_choices[pick(len(inner_choices))]
    for at in range(2 + pick(4)):
        item = title(outer, at)
        open_path = (item,)
        below = pick(3)
        if below == 0:
            for sub in range(1 + pick(3)):
                subitem = title(inner, sub)
                open_path = (item, subitem)
                if pick(2):
                    text((item, subitem))
        elif below == 1:
            subtitle = title("", 0)
            open_path = (item, subtitle)
            if pick(2):
                text((item, subtitle))
        elif pick(2):
            text((item,))
    if blocks[-1].kind == "heading":
        text(open_path)
    return blocks, truth


def test_random_agendas_never_carry_the_title_of_another_item() -> None:
    total = incomplete = 0
    for seed in range(300):
        blocks, truth = random_agenda(seed)
        for chunk in split(*blocks):
            for mark in re.findall(r"m\d{3}", chunk.text):
                if not is_part_of(chunk.section, truth[mark]):
                    raise AssertionError((seed, mark, chunk.section, truth[mark]))
                total += 1
                incomplete += chunk.section != truth[mark]
    assert incomplete < total * CEILING


def is_part_of(found: tuple[str, ...], whole: tuple[str, ...]) -> bool:
    rest = iter(whole)
    return all(name in rest for name in found)


@pytest.mark.parametrize("limit", [240, LIMIT])
def test_random_documents_never_carry_a_title_that_does_not_contain_the_text(limit: int) -> None:
    total = incomplete = 0
    for seed in range(150):
        blocks, truth = random_contract(seed, limit)
        for chunk in split(*blocks, limit=limit):
            assert len(chunk.text) <= limit, seed
            for mark in re.findall(r"m\d{3}", chunk.text):
                assert is_part_of(chunk.section, truth[mark]), (seed, mark, chunk.section, truth[mark])
                total += 1
                incomplete += chunk.section != truth[mark]
    # A regra prefere omitir; este teto acusa se ela passar a omitir muito mais.
    assert incomplete < total * CEILING
