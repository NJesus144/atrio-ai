from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

BlockKind = Literal["title", "heading", "text", "table"]


class Refusal(StrEnum):
    EMPTY = "ARQUIVO_VAZIO"
    TOO_LARGE = "ARQUIVO_GRANDE_DEMAIS"
    NOT_PDF = "NAO_E_PDF"
    ENCRYPTED = "ARQUIVO_COM_SENHA"
    CORRUPTED = "ARQUIVO_CORROMPIDO"
    TOO_MANY_PAGES = "PAGINAS_DEMAIS"
    NO_TEXT = "PDF_SEM_TEXTO"


class SkipReason(StrEnum):
    NO_TEXT = "PAGINA_SEM_TEXTO"
    ONLY_IMAGE = "PAGINA_SOMENTE_IMAGEM"
    UNREAD_IMAGE = "IMAGEM_NAO_LIDA"


class RefusedFile(Exception):
    def __init__(self, code: Refusal) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True)
class Page:
    number: int
    text: str


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    page: int
    order: int
    article: str | None = None
    rows: tuple[tuple[str, ...], ...] = ()


@dataclass(frozen=True)
class Skipped:
    page: int
    reason: SkipReason


@dataclass(frozen=True)
class Document:
    content_hash: str
    pages: tuple[Page, ...]
    blocks: tuple[Block, ...]
    skipped: tuple[Skipped, ...]
