"""Ordena trechos pelo significado, sozinho ou junto com a busca por palavras."""

from collections.abc import Sequence
from math import sqrt, sumprod

from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.retrieval.search import Ranker, tie_order
from atrio_worker.retrieval.vectors import InputType, Vector, VectorStore
from atrio_worker.spending.errors import StopRun

# Constante usual da soma das posições (Reciprocal Rank Fusion).
RRF = 60


class MeaningRanker:
    """Compara a pergunta com todos os trechos recebidos. Só usa vetores já guardados."""

    def __init__(self, store: VectorStore) -> None:
        self._store = store

    def rank(self, question: str, chunks: Sequence[Chunk]) -> list[Chunk]:
        if not chunks:
            return []
        wanted = self._store.find([question], InputType.QUERY).get(question)
        if wanted is None:
            raise StopRun("A pergunta não tem vetor. Prepare os vetores antes da busca.")
        vectors = self._store.find([chunk.search_text for chunk in chunks], InputType.DOCUMENT)
        missing = [chunk for chunk in chunks if chunk.search_text not in vectors]
        if missing:
            raise StopRun(
                f"Trechos sem vetor: {len(missing)}, o primeiro em {missing[0].document_id}. "
                "Prepare os vetores antes da busca."
            )
        scores = {chunk.id: _cosine(wanted, vectors[chunk.search_text]) for chunk in chunks}
        return sorted(chunks, key=lambda chunk: (-scores[chunk.id], tie_order(chunk)))


class FusionRanker:
    """Soma das posições em cada lista. As notas das buscas têm escalas diferentes e não se comparam."""

    def __init__(self, *rankers: Ranker) -> None:
        self._rankers = rankers

    def rank(self, question: str, chunks: Sequence[Chunk]) -> list[Chunk]:
        scores: dict[str, float] = {}
        for ranker in self._rankers:
            for position, chunk in enumerate(ranker.rank(question, chunks), start=1):
                scores[chunk.id] = scores.get(chunk.id, 0) + 1 / (RRF + position)
        found = [chunk for chunk in chunks if chunk.id in scores]
        return sorted(found, key=lambda chunk: (-scores[chunk.id], tie_order(chunk)))


def _cosine(one: Vector, two: Vector) -> float:
    return sumprod(one, two) / sqrt(sumprod(one, one) * sumprod(two, two))
