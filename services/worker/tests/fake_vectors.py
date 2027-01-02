"""Vetores de mentira: textos com palavras em comum ficam parecidos."""

import re
from collections.abc import Sequence
from pathlib import Path
from zlib import crc32

from atrio_worker.retrieval.meaning import FusionRanker, MeaningRanker
from atrio_worker.retrieval.search import Ranker
from atrio_worker.retrieval.vectors import DIMENSION, InputType, Vector, VectorStore
from atrio_worker.retrieval.words import WordRanker
from atrio_worker.spending.calls import PaidRequest, ServiceReply


def embed(text: str) -> list[float]:
    vector = [0.01] * DIMENSION
    for word in re.findall(r"[a-zà-ú]{4,}", text.lower()):
        vector[crc32(word.encode()) % DIMENSION] += 1
    return vector


class EveryVector(VectorStore):
    """Tem o vetor de qualquer texto."""

    def __init__(self) -> None:
        super().__init__(Path("/nao-existe"))

    def find(self, texts: Sequence[str], input_type: InputType) -> dict[str, Vector]:
        return {text: embed(text) for text in texts}


class FakeCohere:
    """Serviço simulado, que guarda os pedidos."""

    def __init__(self) -> None:
        self.requests: list[PaidRequest] = []

    def __call__(self, request: PaidRequest) -> ServiceReply:
        self.requests.append(request)
        return ServiceReply([embed(text) for text in request.body["texts"]], 10)

    def texts(self, input_type: InputType) -> list[str]:
        return [t for r in self.requests if r.body["input_type"] == input_type for t in r.body["texts"]]


MEANING = MeaningRanker(EveryVector())
RANKERS: dict[str, Ranker] = {
    "words": WordRanker(),
    "meaning": MEANING,
    "both": FusionRanker(WordRanker(), MEANING),
}
