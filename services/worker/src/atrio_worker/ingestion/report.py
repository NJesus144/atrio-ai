"""Relatório de qualidade da ingestão, em Markdown, para a pessoa que confere os documentos."""

import re
from collections import Counter
from collections.abc import Sequence
from enum import StrEnum
from statistics import median

from atrio_worker.ingestion.document import Doubt, NotTable, Refusal, SkipReason
from atrio_worker.ingestion.library import Reason, Result, Status
from atrio_worker.ingestion.store import DocumentKey, Record, Version
from atrio_worker.privacy import MARKERS, mask_personal_data

LABELS: dict[StrEnum, str] = {
    Refusal.EMPTY: "arquivo vazio",
    Refusal.TOO_LARGE: "arquivo grande demais",
    Refusal.NOT_PDF: "o arquivo não é um PDF",
    Refusal.ENCRYPTED: "arquivo com senha",
    Refusal.CORRUPTED: "arquivo corrompido",
    Refusal.TOO_MANY_PAGES: "páginas demais",
    Refusal.NO_TEXT: "PDF sem texto",
    SkipReason.NO_TEXT: "página sem texto",
    SkipReason.ONLY_IMAGE: "página só com imagem",
    SkipReason.UNREAD_IMAGE: "a página tem uma imagem que não foi lida",
    Doubt.HEADER: "cabeçalho incerto",
    Doubt.ROWS: "divisão das linhas incerta",
    Doubt.COLUMNS: "divisão das colunas incerta",
    Doubt.LIMITS: "início ou fim incerto",
    Doubt.CONTINUATION: "pode continuar em outra página",
    Doubt.MERGED_CELLS: "células mescladas",
    Doubt.SPLIT_WORD: "palavra, data ou código pode estar partido em duas linhas",
    NotTable.PROSE: "texto em colunas",
    NotTable.SUMMARY: "sumário",
    NotTable.LIST: "lista",
    NotTable.SIGNATURES: "assinaturas",
    NotTable.LETTERHEAD: "timbre",
    NotTable.NO_HEADER: "duas colunas sem cabeçalho",
    Reason.NO_FILE: "arquivo não encontrado",
    Reason.NO_ID: "sem identificação",
    Reason.NO_BUILDING: "sem prédio confirmado",
    Reason.NO_TYPE: "sem tipo confirmado",
    Reason.TYPE_WITHOUT_READER: "tipo que nenhum perfil pode ler",
    Reason.REPEATED_ID: "a mesma identificação aparece mais de uma vez",
    Reason.PERSONAL_DATA_IN_ID: "dado pessoal na identificação",
    Reason.DELETED: "documento excluído",
    Reason.DELETED_CONTENT: "mesmo conteúdo de um documento excluído do prédio",
    Reason.SAME_CONTENT: "mesmo conteúdo de outro documento do prédio",
    Reason.SAME_CONTENT_OTHER_TYPE: "mesmo conteúdo de outro documento do prédio, com outro tipo",
    Reason.PERSONAL_DATA_LEFT: "um dado pessoal não pôde ser mascarado com segurança",
    Reason.CHANGED_MEANWHILE: "o documento mudou durante o envio; envie de novo",
    Reason.FAILED_ACCESS: "falha ao conferir o acesso, que continua o antigo; envie de novo",
    Reason.FAILED_LOOKUP: "falha ao consultar o acervo",
    Reason.FAILED_READ: "falha ao ler o arquivo",
    Reason.FAILED_MASK: "falha ao mascarar",
    Reason.FAILED_SPLIT: "falha ao dividir em trechos",
    Reason.FAILED_SAVE: "falha ao gravar",
    Reason.FAILED_ACTIVATION: "falha ao liberar",
    Reason.FAILED_ERASE: "falha ao apagar",
}
AVAILABLE = (Status.PUBLISHED, Status.UNCHANGED)
Row = Sequence[object]


def write_report(
    results: Sequence[Result], ignored: Sequence[str] = (), lost: Sequence[tuple[DocumentKey, str]] = ()
) -> str:
    """`lost` são os textos marcados por uma pessoa que não deixam o documento na busca."""
    done = [(result, result.version) for result in results if result.status in AVAILABLE and result.version]
    masked = sum((version.masked for _, version in done), Counter[str]())
    sizes = [len(chunk.text) for _, version in done for chunk in version.chunks]
    tables = [block for _, version in done for block in version.document.blocks if block.rows]
    refused = [(r, table) for r, version in done for table in version.document.refused_tables]
    counted = {
        "Documentos liberados": len(done),
        "Documentos recusados": sum(result.status == Status.REFUSED for result in results),
        "Documentos bloqueados": sum(result.status == Status.BLOCKED for result in results),
        "Documentos repetidos": sum(result.status == Status.REPEATED for result in results),
        "Arquivos ignorados": len(ignored),
        "Páginas": sum(len(version.document.pages) for _, version in done),
        "Tabelas sem dúvida": sum(not table.doubts for table in tables),
        "Tabelas com dúvida": sum(bool(table.doubts) for table in tables),
        "Possíveis tabelas mantidas como texto": len(refused),
        "Trechos": len(sizes),
    }
    if sizes:
        middle = f"{median(sizes):g}".replace(".", ",")
        size = f"menor {min(sizes)}, mediana {middle}, maior {max(sizes)}"
        counted_rows: list[Row] = [*counted.items(), ("Caracteres por trecho", size)]
    else:
        counted_rows = [*counted.items()]
    sections = [
        "# Relatório da ingestão",
        _section("Resumo", ("Item", "Resultado"), counted_rows),
        _section(
            "Dados pessoais mascarados",
            ("Tipo", "Quantidade"),
            [(marker.strip("[]"), masked[marker]) for marker in dict.fromkeys(MARKERS.values())],
        ),
        _section(
            "Recusados",
            ("Prédio", "Documento", "Motivo", "Versão anterior"),
            _not_done(results, Status.REFUSED),
        ),
        _section(
            "Bloqueados",
            ("Prédio", "Documento", "Motivo", "Versão anterior"),
            _not_done(results, Status.BLOCKED),
        ),
        _section(
            "Repetidos",
            ("Prédio", "Documento", "Igual a"),
            [
                (r.building, r.document_id, r.record.key.document_id)
                for r in results
                if r.status == Status.REPEATED and r.record
            ],
        ),
        _section(
            "Fora da busca até uma pessoa conferir",
            (
                "Prédio",
                "Documento",
                "Texto marcado que falta, se repete, está num título ou se cruza com outro",
            ),
            [(key.building, key.document_id, text) for key, text in lost],
        ),
        _section("Arquivos ignorados", ("Arquivo",), [(name,) for name in ignored]),
        _section(
            "Páginas ignoradas",
            ("Prédio", "Documento", "Página", "Motivo"),
            [
                (r.building, r.document_id, skipped.page, LABELS[skipped.reason])
                for r, version in done
                for skipped in version.document.skipped
            ],
        ),
        _section(
            "Tabelas para conferir",
            ("Prédio", "Documento", "Página", "Situação", "Motivo"),
            [
                *(
                    (
                        r.building,
                        r.document_id,
                        _pages(block.row_pages),
                        "tabela com dúvida",
                        _doubts(block.doubts),
                    )
                    for r, version in done
                    for block in version.document.blocks
                    if block.rows and block.doubts
                ),
                *(
                    (r.building, r.document_id, table.page, "mantida como texto", LABELS[table.reason])
                    for r, table in refused
                ),
            ],
        ),
        _section(
            "Sem título ou sem data",
            ("Prédio", "Documento", "Falta"),
            [
                (r.building, r.document_id, " e ".join(missing))
                for r, _ in done
                if r.record
                and (
                    missing := [n for n, v in (("título", r.record.title), ("data", r.record.date)) if not v]
                )
            ],
        ),
        _section(
            "Liberados",
            ("Prédio", "Documento", "Título", "Tipo", "Páginas", "Tabelas", "Trechos", "Dados mascarados"),
            [_released(result, version) for result, version in done],
        ),
    ]
    return "\n\n".join(sections) + "\n"


def _not_done(results: Sequence[Result], status: Status) -> list[Row]:
    return [
        (
            result.building or "não informado",
            result.document_id or "não informado",
            LABELS[result.reason] if result.reason else "",
            _previous(result.previous),
        )
        for result in results
        if result.status == status
    ]


def _previous(record: Record | None) -> str:
    if record is None:
        return "não há"
    if record.restrictions:
        return "continua disponível, só para quem pode ler o tipo antigo e o novo"
    return "continua disponível"


def _released(result: Result, version: Version) -> Row:
    record = result.record
    return (
        result.building,
        result.document_id,
        record.title if record else "",
        record.doc_type if record else "",
        len(version.document.pages),
        sum(bool(block.rows) for block in version.document.blocks),
        len(version.chunks),
        version.masked.total(),
    )


def _doubts(doubts: Sequence[Doubt]) -> str:
    return "; ".join(LABELS[doubt] for doubt in doubts)


def _pages(pages: Sequence[int]) -> str:
    return ", ".join(str(page) for page in sorted(set(pages)))


def _section(title: str, header: Sequence[str], rows: Sequence[Row]) -> str:
    if not rows:
        return f"## {title}\n\nNenhum."
    lines = [header, ["---"] * len(header), *([_cell(value) for value in row] for row in rows)]
    return f"## {title}\n\n" + "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _cell(value: object) -> str:
    text = mask_personal_data(" ".join(str(value).split()))
    return re.sub(r"([\\`*_|<>\[\]])", r"\\\1", text)
