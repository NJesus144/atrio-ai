"""Busca os trechos que respondem a uma pergunta, só nos documentos que a pessoa pode ler."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from time import monotonic
from typing import Any, Protocol
from uuid import uuid4

from atrio_worker.contracts import question_request
from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.ingestion.library import Library
from atrio_worker.logging import log_event
from atrio_worker.privacy import mask_personal_data
from atrio_worker.retrieval.rules import Rules

MAX_RESULTS = 10


class InvalidQuestion(ValueError):
    pass


class Ranker(Protocol):
    def rank(self, question: str, chunks: Sequence[Chunk]) -> list[Chunk]:
        """Devolve só os trechos relacionados à pergunta, sem repetir, do melhor para o pior."""
        ...


def tie_order(chunk: Chunk) -> tuple[str, str, int]:
    return (chunk.building, chunk.document_id, chunk.order)


@dataclass(frozen=True)
class Found:
    # Já mascarada: é a única forma da pergunta que segue adiante.
    question: str
    chunks: tuple[Chunk, ...]


class Search:
    def __init__(self, library: Library, ranker: Ranker, rules: Rules) -> None:
        self._library = library
        self._rules = rules
        self._ranker = ranker

    def find(self, person: dict[str, Any], today: date, question: str) -> Found:
        start = monotonic()
        if not question_request.accepts({"question": question}):
            _log(start, "PERGUNTA_INVALIDA")
            raise InvalidQuestion
        masked = mask_personal_data(question)
        ranked = self._ranker.rank(masked, self._readable_chunks(person, today))
        _log(start)
        return Found(masked, tuple(ranked[:MAX_RESULTS]))

    def _readable_chunks(self, person: dict[str, Any], today: date) -> list[Chunk]:
        records = self._library.documents_for(person, today)
        documents = [self._rules.open(self._library, person, today, record.key) for record in records]
        return [chunk for document in documents if document for chunk in document.version.chunks]


def _log(start: float, error_code: str | None = None) -> None:
    event: dict[str, Any] = {
        "trace_id": str(uuid4()),
        "stage": "search",
        "result": "error" if error_code else "ok",
        "duration_ms": round((monotonic() - start) * 1000),
    }
    log_event({**event, "error_code": error_code} if error_code else event)
