"""Ordena trechos pelas palavras em comum com a pergunta (BM25)."""

import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from math import log

import snowballstemmer

from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.privacy import MARKERS
from atrio_worker.retrieval.search import tie_order

# Valores usuais do BM25: peso da repetição e do tamanho do trecho.
K1 = 1.2
B = 0.75

WORD = re.compile(r"[0-9a-z]+")
MARKER = re.compile("|".join(map(re.escape, MARKERS.values())))
# Palavras de ligação, sem acento: sozinhas, não relacionam um trecho à pergunta.
CONNECTIVES = frozenset(
    WORD.findall(
        "a o as os um uma uns umas de do da dos das em no na nos nas por pelo pela pelos pelas para pra com"
        " ao aos e ou que se qual quais quem quando onde como quanto quanta quantos quantas"
        " isso isto esse essa este esta eu ele ela eles elas meu minha meus minhas seu sua seus suas"
        " ser sao foi era"
    )
)
# O Snowball separa "animal" de "animais"; aqui o plural vira singular antes.
PLURALS = (
    ("oes", "ao"),
    ("aes", "ao"),
    ("ais", "al"),
    ("eis", "el"),
    ("ois", "ol"),
    ("uis", "ul"),
    ("is", "el"),
    ("il", "el"),
    ("res", "r"),
    ("ns", "m"),
    ("s", ""),
)


class WordRanker:
    def rank(self, question: str, chunks: Sequence[Chunk]) -> list[Chunk]:
        reducer = _Reducer()
        # Em ordem fixa, para a soma das notas não variar entre execuções.
        wanted = list(dict.fromkeys(reducer.terms(MARKER.sub(" ", question))))
        counts = [Counter(reducer.terms(chunk.search_text)) for chunk in chunks]
        sizes = [count.total() for count in counts]
        average = sum(sizes) / len(sizes) if any(sizes) else 1
        weights: dict[str, float] = {}
        for term in wanted:
            having = sum(term in count for count in counts)
            weights[term] = log(1 + (len(chunks) - having + 0.5) / (having + 0.5))

        scored: list[tuple[float, Chunk]] = []
        for chunk, count, size in zip(chunks, counts, sizes, strict=True):
            damping = K1 * (1 - B + B * size / average)
            score = sum(weights[term] * count[term] * (K1 + 1) / (count[term] + damping) for term in wanted)
            if score > 0:
                scored.append((score, chunk))
        scored.sort(key=lambda item: (-item[0], tie_order(item[1])))
        return [chunk for _, chunk in scored]


class _Reducer:
    """Reduz palavras à raiz. Guarda as já vistas só durante uma busca."""

    def __init__(self) -> None:
        stemmer = snowballstemmer.stemmer("portuguese")  # pyright: ignore[reportUnknownMemberType]
        self._stem: Callable[[str], str] = stemmer.stemWord  # pyright: ignore[reportUnknownMemberType]
        self._roots: dict[str, str] = {}

    def terms(self, text: str) -> list[str]:
        decomposed = unicodedata.normalize("NFD", text.lower())
        plain = "".join(char for char in decomposed if not unicodedata.combining(char))
        return [self._root(word) for word in WORD.findall(plain) if word not in CONNECTIVES]

    def _root(self, word: str) -> str:
        if word not in self._roots:
            self._roots[word] = self._stem(_singular(word))
        return self._roots[word]


def _singular(word: str) -> str:
    if len(word) > 3:
        for plural, singular in PLURALS:
            if word.endswith(plural):
                return word.removesuffix(plural) + singular
    return word
