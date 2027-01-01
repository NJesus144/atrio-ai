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


class Doubt(StrEnum):
    """Motivo para uma pessoa conferir a tabela no documento original."""

    HEADER = "CABECALHO_INCERTO"
    ROWS = "LINHAS_INCERTAS"
    COLUMNS = "COLUNAS_INCERTAS"
    LIMITS = "INICIO_OU_FIM_INCERTO"
    CONTINUATION = "CONTINUACAO_INCERTA"
    MERGED_CELLS = "CELULAS_MESCLADAS"
    SPLIT_WORD = "PALAVRA_PARTIDA"


class NotTable(StrEnum):
    """Forma de texto pela qual um trecho com colunas alinhadas não virou tabela."""

    PROSE = "TEXTO_EM_COLUNAS"
    SUMMARY = "SUMARIO"
    LIST = "LISTA"
    SIGNATURES = "ASSINATURAS"
    LETTERHEAD = "TIMBRE"
    NO_HEADER = "DUAS_COLUNAS_SEM_CABECALHO"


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
    # Timbre ou rodapé: não interrompe o artigo nem a seção em volta.
    repeated: bool = False
    # Só nas tabelas: a primeira linha é o cabeçalho.
    rows: tuple[tuple[str, ...], ...] = ()
    row_pages: tuple[int, ...] = ()
    source_text: str = ""
    doubts: tuple[Doubt, ...] = ()
    # Espaços de `text` que eram quebras de linha na folha.
    breaks: tuple[int, ...] = ()


@dataclass(frozen=True)
class Skipped:
    page: int
    reason: SkipReason


@dataclass(frozen=True)
class RefusedTable:
    """Trecho mantido como texto, para uma pessoa poder conferir se era tabela."""

    page: int
    reason: NotTable


@dataclass(frozen=True)
class Document:
    content_hash: str
    pages: tuple[Page, ...]
    blocks: tuple[Block, ...]
    skipped: tuple[Skipped, ...]
    refused_tables: tuple[RefusedTable, ...] = ()
