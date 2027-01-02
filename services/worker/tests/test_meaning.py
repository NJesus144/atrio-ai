from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path

import pytest
from fake_vectors import FakeCohere, embed
from test_search import DIRECTOR, RESIDENT, TODAY, library_with, names

from atrio_worker.config import Config
from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.ingestion.library import Library
from atrio_worker.retrieval.meaning import FusionRanker, MeaningRanker
from atrio_worker.retrieval.rules import Rules
from atrio_worker.retrieval.search import Ranker, Search
from atrio_worker.retrieval.vectors import DIMENSION, InputType, Vector, VectorStore, fetch, missing_requests
from atrio_worker.spending.calls import PaidCalls, PaidRequest, ServiceReply
from atrio_worker.spending.errors import ServiceFailed, StopRun
from atrio_worker.spending.prices import Budget

QUESTION = "Quando fecha?"


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config("local", data_folder=tmp_path / "data")


@pytest.fixture
def store(config: Config) -> VectorStore:
    return VectorStore(config.data_folder)


def chunks_of(library: Library) -> list[Chunk]:
    records = library.documents_for(DIRECTOR, TODAY)
    documents = [library.read(DIRECTOR, TODAY, record.key) for record in records]
    return [chunk for document in documents if document for chunk in document.version.chunks]


def towards(*start: float) -> Vector:
    return [*start, *[0.0] * (DIMENSION - len(start))]


def test_meaning_orders_every_chunk_by_cosine_with_a_fixed_tie(store: VectorStore) -> None:
    library = library_with(
        *(("aurora", name, "ata", f"Texto {name}.") for name in ("longe", "b", "a", "perto", "oposto"))
    )
    chunks = chunks_of(library)
    # O tamanho do vetor não conta: o de "longe" é o maior.
    vectors = {
        "longe": towards(50, 100),
        "b": towards(3, 3),
        "a": towards(3, 3),
        "perto": towards(0.2, 0.1),
        "oposto": towards(-1),
    }
    store.save([QUESTION], InputType.QUERY, [towards(1)])
    for chunk in chunks:
        store.save([chunk.search_text], InputType.DOCUMENT, [vectors[chunk.document_id]])
    for order in (chunks, chunks[::-1]):
        ranked = MeaningRanker(store).rank(QUESTION, order)
        assert names(ranked) == ["perto", "a", "b", "longe", "oposto"]


def test_both_searches_together_add_the_positions() -> None:
    library = library_with(*(("aurora", name, "ata", f"Texto {name}.") for name in "abcd"))
    by_name = {chunk.document_id: chunk for chunk in chunks_of(library)}

    class Fixed:
        def __init__(self, order: str) -> None:
            self._order = order

        def rank(self, question: str, chunks: Sequence[Chunk]) -> list[Chunk]:
            return [by_name[name] for name in self._order]

    def fused(*orders: str) -> str:
        rankers: list[Ranker] = [Fixed(order) for order in orders]
        return "".join(names(FusionRanker(*rankers).rank(QUESTION, list(by_name.values()))))

    # c: 1/62 + 1/61; b: 1/61 + 1/63; a: só 1/63; d: só 1/62.
    assert fused("bca", "cdb") == "cbda"
    # Empate exato, nas duas ordens.
    assert fused("ab", "ba") == fused("ba", "ab") == "ab"


def test_an_allowed_chunk_without_a_vector_stops_with_a_clear_error(store: VectorStore) -> None:
    library = library_with(
        ("aurora", "com-vetor", "ata", "A piscina fecha cedo."),
        ("aurora", "sem-vetor", "ata", "A garagem fecha tarde."),
        ("aurora", "proibido", "ata_restrita", "Reunião fechada."),
    )
    search = Search(library, FusionRanker(MeaningRanker(store)), Rules())
    with pytest.raises(StopRun, match="A pergunta não tem vetor"):
        search.find(RESIDENT, TODAY, QUESTION)
    store.save([QUESTION], InputType.QUERY, [embed(QUESTION)])
    texts = {chunk.document_id: chunk.search_text for chunk in chunks_of(library)}
    store.save([texts["com-vetor"]], InputType.DOCUMENT, [embed(texts["com-vetor"])])
    with pytest.raises(StopRun, match="Trechos sem vetor: 1, o primeiro em sem-vetor"):
        search.find(RESIDENT, TODAY, QUESTION)
    store.save([texts["sem-vetor"]], InputType.DOCUMENT, [embed(texts["sem-vetor"])])
    # O proibido continua sem vetor, e nem isso aparece para quem não pode ler.
    assert len(search.find(RESIDENT, TODAY, QUESTION).chunks) == 2


def test_the_request_follows_the_model_and_never_cuts_a_text(store: VectorStore) -> None:
    texts = [f"Texto {number}" for number in range(97)]
    first, second = missing_requests(store, [*texts, *texts], InputType.DOCUMENT)
    assert first == PaidRequest(
        "us.cohere.embed-v4:0",
        {
            "texts": texts[:96],
            "input_type": "search_document",
            "embedding_types": ["float"],
            "output_dimension": 1536,
            "truncate": "NONE",
        },
    )
    assert second.body["texts"] == texts[96:]
    [query] = missing_requests(store, ["a"], InputType.QUERY)
    assert query.body["input_type"] == "search_query"


def test_a_saved_vector_is_not_charged_again(config: Config, store: VectorStore) -> None:
    calls, cohere = PaidCalls(config, paid=True), FakeCohere()
    fetch(store, calls, missing_requests(store, ["a", "b"], InputType.DOCUMENT), cohere)
    fetch(store, calls, missing_requests(store, ["b", "c", "a"], InputType.DOCUMENT), cohere)
    assert [request.body["texts"] for request in cohere.requests] == [["a", "b"], ["c"]]
    # A mesma frase como pergunta é outro vetor.
    assert missing_requests(store, ["a"], InputType.QUERY)
    assert list(store.find(["a"], InputType.DOCUMENT)["a"]) == embed("a")


def test_a_run_that_stops_halfway_continues_without_paying_again(config: Config, store: VectorStore) -> None:
    texts = [f"Texto {number}" for number in range(200)]
    cohere = FakeCohere()

    def fails_on_the_third(request: PaidRequest) -> ServiceReply:
        if len(cohere.requests) == 2:
            raise RuntimeError
        return cohere(request)

    calls = PaidCalls(config, paid=True)
    with pytest.raises(ServiceFailed):
        fetch(store, calls, missing_requests(store, texts, InputType.DOCUMENT), fails_on_the_third)
    cohere = FakeCohere()
    fetch(store, calls, missing_requests(store, texts, InputType.DOCUMENT), cohere)
    assert cohere.texts(InputType.DOCUMENT) == texts[192:]


def test_the_ceiling_holds_for_the_vectors(config: Config, store: VectorStore) -> None:
    limited = PaidCalls(Config("local", answers_ceiling=Decimal(0), data_folder=config.data_folder), True)
    cohere = FakeCohere()
    with pytest.raises(StopRun, match="Teto de gasto"):
        fetch(store, limited, missing_requests(store, ["a"], InputType.QUERY), cohere)
    assert not cohere.requests and limited.spent(Budget.ANSWERS) == 0


def test_the_data_folder_is_only_for_the_owner(config: Config, tmp_path: Path) -> None:
    VectorStore(config.data_folder).save(["a"], InputType.QUERY, [embed("a")])
    other = Config("local", data_folder=tmp_path / "x" / "other")
    PaidCalls(other, paid=True).call(PaidRequest("us.cohere.embed-v4:0", {"texts": ["a"]}), FakeCohere())
    for folder in (config.data_folder, other.data_folder):
        assert folder.stat().st_mode & 0o777 == 0o700


def test_unreadable_vectors_are_a_clear_error(config: Config, store: VectorStore) -> None:
    store.save(["a"], InputType.QUERY, [[1.0]])
    with pytest.raises(StopRun, match="não podem ser lidos"):
        store.find(["a"], InputType.QUERY)
    (config.data_folder / "vectors.db").write_text("estragado" * 200, encoding="utf-8")
    with pytest.raises(StopRun, match="não podem ser lidos"):
        store.find(["a"], InputType.QUERY)
