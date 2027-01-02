"""Guarda os vetores no computador e pede só os que faltam."""

import hashlib
import json
import sqlite3
from array import array
from collections.abc import Generator, Sequence
from contextlib import closing, contextmanager
from enum import StrEnum
from pathlib import Path

from atrio_worker.spending.calls import PaidCalls, PaidRequest, Send
from atrio_worker.spending.errors import StopRun
from atrio_worker.spending.files import outside_repository, private_folder

MODEL = "us.cohere.embed-v4:0"
DIMENSION = 1536
MAX_TEXTS = 96

type Vector = Sequence[float]


class InputType(StrEnum):
    DOCUMENT = "search_document"
    QUERY = "search_query"


class VectorStore:
    def __init__(self, data_folder: Path) -> None:
        self._folder = outside_repository(data_folder)
        self._path = self._folder / "vectors.db"

    def find(self, texts: Sequence[str], input_type: InputType) -> dict[str, Vector]:
        """Devolve só os textos que têm vetor."""
        if not self._path.exists():
            return {}
        found: dict[str, Vector] = {}
        with self._open() as database:
            for text in texts:
                row = database.execute(
                    "SELECT vector FROM vectors WHERE id = ?", (_id(text, input_type),)
                ).fetchone()
                if row:
                    vector = array("d", row[0])
                    if len(vector) != DIMENSION:
                        raise ValueError
                    found[text] = vector
        return found

    def save(self, texts: Sequence[str], input_type: InputType, vectors: Sequence[Vector]) -> None:
        """Grava todos ou nenhum: um lote pela metade mudaria o pedido seguinte e seria cobrado de novo."""
        rows = [
            (_id(text, input_type), array("d", vector).tobytes())
            for text, vector in zip(texts, vectors, strict=True)
        ]
        private_folder(self._folder)
        with self._open() as database:
            database.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?)", rows)

    @contextmanager
    def _open(self) -> Generator[sqlite3.Connection]:
        try:
            with closing(sqlite3.connect(self._path)) as database, database:
                database.execute("CREATE TABLE IF NOT EXISTS vectors (id TEXT PRIMARY KEY, vector BLOB)")
                yield database
        except (sqlite3.Error, ValueError, TypeError):
            raise StopRun(f"Os vetores guardados não podem ser lidos ou gravados: {self._path}") from None


def missing_requests(store: VectorStore, texts: Sequence[str], input_type: InputType) -> list[PaidRequest]:
    unique = list(dict.fromkeys(texts))
    saved = store.find(unique, input_type)
    missing = [text for text in unique if text not in saved]
    return [
        PaidRequest(
            MODEL,
            {
                "texts": missing[start : start + MAX_TEXTS],
                "input_type": input_type.value,
                "embedding_types": ["float"],
                "output_dimension": DIMENSION,
                # Texto grande demais é recusado pelo serviço, nunca cortado.
                "truncate": "NONE",
            },
        )
        for start in range(0, len(missing), MAX_TEXTS)
    ]


def fetch(store: VectorStore, calls: PaidCalls, requests: Sequence[PaidRequest], send: Send) -> None:
    for request in requests:
        reply = calls.call(request, send)
        store.save(request.body["texts"], InputType(request.body["input_type"]), reply.body)


def _id(text: str, input_type: InputType) -> str:
    return hashlib.sha256(json.dumps([text, MODEL, DIMENSION, input_type]).encode()).hexdigest()
