import json
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fake_vectors import RANKERS
from test_library import fake_read, person

from atrio_worker.contracts import load_contract
from atrio_worker.ingestion import Chunk
from atrio_worker.ingestion import library as library_module
from atrio_worker.ingestion.library import Library, Status, Submission
from atrio_worker.ingestion.store import DocumentKey, MemoryStore
from atrio_worker.retrieval.rules import Rules
from atrio_worker.retrieval.search import MAX_RESULTS, InvalidQuestion, Ranker, Search
from atrio_worker.retrieval.words import WordRanker

TODAY = date(2026, 12, 28)
POLICY = load_contract("access/policy.json")["profiles"]
DOC_TYPES = sorted({doc_type for rule in POLICY.values() for doc_type in rule["document_types"]})
RESIDENT = person("morador", "aurora")
DIRECTOR = person("diretoria")
WORDS = WordRanker()
in_every_search = pytest.mark.parametrize("ranker", RANKERS.values(), ids=RANKERS)

type Entry = tuple[str, str, str, str]


def publish(library: Library, building: str, name: str, doc_type: str, text: str | None) -> Status:
    content = text.encode() if text else None
    return library.publish(Submission(building, name, doc_type, "Documento", TODAY, content)).status


def library_with(*entries: Entry) -> Library:
    library = Library(MemoryStore(), 2000, fake_read)
    for entry in entries:
        assert publish(library, *entry) == Status.PUBLISHED
    return library


def find(
    library: Library,
    question: str,
    who: dict[str, Any] = RESIDENT,
    today: date = TODAY,
    ranker: Ranker = WORDS,
) -> tuple[Chunk, ...]:
    return Search(library, ranker, Rules()).find(who, today, question).chunks


def names(chunks: Sequence[Chunk]) -> list[str]:
    return [chunk.document_id for chunk in chunks]


def check_every_profile_finds_only_its_documents(ranker: Ranker) -> None:
    library = library_with(
        *(
            (building, f"{building}-{doc_type}", doc_type, f"Multa {building} {doc_type}.")
            for building in ("aurora", "ipes")
            for doc_type in DOC_TYPES
        )
    )
    for profile, rule in POLICY.items():
        buildings = {"all": ("aurora", "ipes"), "linked": ("aurora",), "none": ()}[rule["buildings"]]
        allowed = {f"{building}-{doc_type}" for building in buildings for doc_type in rule["document_types"]}
        found: set[str] = set()
        for building in ("aurora", "ipes"):
            for doc_type in DOC_TYPES:
                result = names(
                    find(library, f"{building} {doc_type}", person(profile, "aurora"), ranker=ranker)
                )
                assert len(result) <= MAX_RESULTS
                found.update(result)
        assert found == allowed, profile


@in_every_search
def test_every_profile_finds_only_its_documents(ranker: Ranker) -> None:
    check_every_profile_finds_only_its_documents(ranker)


@in_every_search
def test_the_access_test_fails_without_the_filter(ranker: Ranker, monkeypatch: pytest.MonkeyPatch) -> None:
    def allow(_: object) -> bool:
        return True

    monkeypatch.setattr(library_module, "can_read", allow)
    with pytest.raises(AssertionError):
        check_every_profile_finds_only_its_documents(ranker)


def test_returns_at_most_ten_chunks_best_first_without_repeating() -> None:
    texts = [f"A piscina {'fecha cedo ' * number}hoje." for number in range(12)]
    library = library_with(*(("aurora", f"doc-{n}", "ata", text) for n, text in enumerate(texts)))
    chunks = find(library, "Quando a piscina fecha?")
    assert len(chunks) == len({chunk.id for chunk in chunks}) == MAX_RESULTS == 10
    assert "doc-0" not in names(chunks)
    library = library_with(
        ("aurora", "a", "ata", "A piscina é aquecida."),
        ("aurora", "b", "ata", "A piscina fecha cedo."),
    )
    assert names(find(library, "Quando a piscina fecha?")) == ["b", "a"]


def test_a_tie_has_a_fixed_order() -> None:
    entries: list[Entry] = [
        ("ipes", "a", "ata", "Piscina aberta."),
        ("aurora", "c", "ata", "Piscina aberta."),
        ("aurora", "b", "ata", "Aberta piscina."),
    ]
    for order in (entries, entries[::-1]):
        assert names(find(library_with(*order), "piscina", DIRECTOR)) == ["b", "c", "a"]


def test_the_link_dates_are_respected() -> None:
    library = library_with(("aurora", "doc", "ata", "A piscina fecha cedo."))
    who = person("morador", "aurora")
    who["links"][0]["end"] = "2026-12-28"
    assert names(find(library, "piscina", who)) == ["doc"]
    assert find(library, "piscina", who, date(2026, 12, 29)) == ()
    assert find(library, "piscina", {**who, "active": False}) == ()


def test_a_change_in_the_record_holds_in_the_next_search() -> None:
    text = "A piscina fecha cedo."
    library = library_with(("aurora", "doc", "ata", text))
    assert names(find(library, "piscina")) == ["doc"]
    # Sem arquivo, só a restrição entra: o trecho guardado continua com o tipo antigo.
    assert publish(library, "aurora", "doc", "ata_restrita", None) == Status.REFUSED
    assert find(library, "piscina") == ()
    assert [chunk.doc_type for chunk in find(library, "piscina", DIRECTOR)] == ["ata"]
    publish(library, "aurora", "doc", "ata", text)
    assert names(find(library, "piscina")) == ["doc"]
    publish(library, "aurora", "doc", "contrato", text)
    assert find(library, "piscina") == ()
    library.delete(DocumentKey("aurora", "doc"), datetime(2026, 12, 28, tzinfo=UTC))
    assert find(library, "piscina", DIRECTOR) == ()


def test_a_forbidden_building_looks_like_one_that_does_not_exist() -> None:
    own: Entry = ("aurora", "doc", "ata", "A multa por barulho é de cem reais.")
    library = library_with(own, ("ipes", "outro", "ata", "No Ipês, a multa por barulho é maior."))
    forbidden = find(library, "Qual é a multa no Ipês?")
    assert names(forbidden) == ["doc"]
    assert forbidden == find(library, "Qual é a multa no Fantasma?")
    assert forbidden == find(library_with(own), "Qual é a multa no Ipês?")
    assert find(library, "Ipês") == find(library, "Fantasma") == ()


@in_every_search
def test_a_forbidden_document_does_not_change_the_result(ranker: Ranker) -> None:
    allowed: list[Entry] = [
        ("aurora", "barulho", "ata", "O barulho termina cedo."),
        ("aurora", "multa", "ata", "A multa aumenta todo ano."),
        ("aurora", "outra-multa", "ata", "A multa dobra."),
    ]
    forbidden: list[Entry] = [
        ("aurora", f"restrita-{number}", "ata_restrita", f"Barulho, barulho e barulho {number}.")
        for number in range(6)
    ]
    question = "Qual é a multa por barulho?"
    expected = find(library_with(*allowed), question, ranker=ranker)
    library = library_with(*allowed, *forbidden)
    assert names(find(library, question))[0] == "barulho"
    assert find(library, question, ranker=ranker) == expected
    # A diretoria lê tudo: para ela, as mesmas palavras mudam o resultado.
    assert find(library, question, DIRECTOR, ranker=ranker) != expected


@pytest.mark.parametrize(
    ("question", "text"),
    [
        ("animal", "Os animais usam coleira."),
        ("animais", "O animal usa coleira."),
        ("MANUTENCAO", "As manutenções são mensais."),
        ("imóveis", "O imovel está vazio."),
        ("fácil", "Acessos fáceis."),
        ("garagem", "Duas garagens."),
        ("elevador", "Os elevadores param."),
        ("multado", "A multa é alta."),
        ("piscína", "Piscinas abertas."),
    ],
)
def test_accents_case_and_word_forms_do_not_matter(question: str, text: str) -> None:
    library = library_with(("aurora", "certo", "ata", text), ("aurora", "errado", "ata", "Nada aqui."))
    assert names(find(library, question)) == ["certo"]


@pytest.mark.parametrize("question", ["bicicleta", "O que é isso?", "de a para o"])
def test_no_word_in_common_returns_nothing(question: str) -> None:
    library = library_with(("aurora", "doc", "ata", "O uso da piscina é para todos."))
    assert find(library, question) == ()
    assert find(library_with(), question) == ()


def test_personal_data_is_masked_before_the_search() -> None:
    received: list[str] = []

    class Spy:
        def rank(self, question: str, chunks: Sequence[Chunk]) -> list[Chunk]:
            received.append(question)
            return list(chunks)

    question = "Multa de 123.456.789-00, (11) 98888-7777 e ana@example.com"
    found = Search(library_with(), Spy(), Rules()).find(RESIDENT, TODAY, question)
    assert received == [found.question] == ["Multa de [CPF], [telefone] e [e-mail]"]


def test_a_mask_in_the_question_does_not_match_a_document() -> None:
    library = library_with(("aurora", "doc", "ata", "Informe CPF, telefone e mail na portaria."))
    assert find(library, "123.456.789-00 (11) 98888-7777 ana@example.com") == ()
    assert names(find(library, "Preciso informar o telefone?")) == ["doc"]


@pytest.mark.parametrize("question", ["", "???", "a" * 1001])
def test_a_question_outside_the_contract_is_refused(
    question: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(InvalidQuestion):
        find(library_with(), question)
    assert json.loads(capsys.readouterr().out)["error_code"] == "PERGUNTA_INVALIDA"


def test_a_chunk_keeps_its_source() -> None:
    library = library_with(("aurora", "doc", "ata", "A Piscina fecha às 22h."))
    [chunk] = find(library, "piscina")
    assert (chunk.building, chunk.document_id, chunk.pages) == ("aurora", "doc", (1,))
    assert chunk.text == "A Piscina fecha às 22h."


def test_the_log_has_no_question_text_or_title(capsys: pytest.CaptureFixture[str]) -> None:
    library = library_with(("aurora", "doc", "ata", "A piscina fecha cedo."))
    capsys.readouterr()
    find(library, "Quando a piscina fecha?")
    event = json.loads(capsys.readouterr().out)
    assert set(event) == {"trace_id", "stage", "result", "duration_ms"}
    assert (event["stage"], event["result"]) == ("search", "ok")
