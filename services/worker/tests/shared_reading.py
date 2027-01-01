from functools import cache

from atrio_worker.ingestion import Document, read_pdf


@cache
def read_once(content: bytes) -> Document:
    """Lê cada PDF do acervo uma vez só, para todos os testes."""
    return read_pdf(content)
