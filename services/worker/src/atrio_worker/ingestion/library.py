"""Libera, lê e exclui documentos. Só daqui um documento fica disponível."""

import hashlib
import json
from collections import Counter
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from time import monotonic
from typing import Any
from uuid import uuid4

from atrio_worker.access import can_read, has_reader
from atrio_worker.contracts import load_contract
from atrio_worker.ingestion.chunks import CHUNKER_VERSION, DocumentSource, split_document
from atrio_worker.ingestion.document import Document, Refusal, RefusedFile
from atrio_worker.ingestion.masking import mask_document, mask_fields
from atrio_worker.ingestion.pdf import read_pdf
from atrio_worker.ingestion.store import (
    Deletion,
    DocumentDeleted,
    DocumentKey,
    DocumentStore,
    Record,
    RecordChanged,
    Version,
)
from atrio_worker.logging import log_event
from atrio_worker.privacy import find_personal_data, mask_personal_data

# Aumente quando a leitura ou a máscara mudar: os documentos são refeitos no próximo envio.
PIPELINE_VERSION = 1
RETENTION = timedelta(days=30)


class Status(StrEnum):
    PUBLISHED = "LIBERADO"
    UNCHANGED = "SEM_MUDANCA"
    REPEATED = "REPETIDO"
    REFUSED = "RECUSADO"
    BLOCKED = "BLOQUEADO"


class Reason(StrEnum):
    NO_FILE = "ARQUIVO_AUSENTE"
    NO_ID = "SEM_IDENTIFICACAO"
    NO_BUILDING = "SEM_PREDIO"
    NO_TYPE = "SEM_TIPO"
    TYPE_WITHOUT_READER = "TIPO_SEM_LEITOR"
    REPEATED_ID = "IDENTIFICACAO_REPETIDA"
    PERSONAL_DATA_IN_ID = "IDENTIFICACAO_COM_DADO_PESSOAL"
    DELETED = "DOCUMENTO_EXCLUIDO"
    DELETED_CONTENT = "CONTEUDO_EXCLUIDO"
    SAME_CONTENT = "MESMO_CONTEUDO"
    SAME_CONTENT_OTHER_TYPE = "MESMO_CONTEUDO_COM_OUTRO_TIPO"
    PERSONAL_DATA_LEFT = "DADO_PESSOAL_RESTANTE"
    CHANGED_MEANWHILE = "ALTERADO_POR_OUTRO_ENVIO"
    FAILED_ACCESS = "FALHA_NO_ACESSO"
    FAILED_LOOKUP = "FALHA_NA_CONSULTA"
    FAILED_READ = "FALHA_NA_LEITURA"
    FAILED_MASK = "FALHA_NA_MASCARA"
    FAILED_SPLIT = "FALHA_NA_DIVISAO"
    FAILED_SAVE = "FALHA_NA_GRAVACAO"
    FAILED_ACTIVATION = "FALHA_NA_LIBERACAO"
    FAILED_ERASE = "FALHA_NA_REMOCAO"


@dataclass(frozen=True)
class Submission:
    """Prédio, tipo, título e data confirmados por uma pessoa."""

    building: str | None
    document_id: str | None
    doc_type: str | None
    title: str | None
    date: date | None
    content: bytes | None
    # O mesmo nome veio mais de uma vez: não dá para saber qual conteúdo ou tipo vale.
    repeated_id: bool = False


@dataclass(frozen=True)
class Result:
    building: str | None
    document_id: str | None
    status: Status
    reason: Reason | Refusal | None = None
    record: Record | None = None
    version: Version | None = None
    # O que segue disponível quando este envio não foi liberado.
    previous: Record | None = None


@dataclass(frozen=True)
class PublishedDocument:
    record: Record
    version: Version


class _Stopped(Exception):
    def __init__(self, status: Status, reason: Reason | Refusal) -> None:
        super().__init__(reason.value)
        self.status = status
        self.reason = reason


class Library:
    def __init__(
        self,
        store: DocumentStore,
        max_chunk_chars: int,
        read: Callable[[bytes], Document] = read_pdf,
    ) -> None:
        self._store = store
        self._max_chunk_chars = max_chunk_chars
        self._read = read
        self._rules = [
            PIPELINE_VERSION,
            CHUNKER_VERSION,
            max_chunk_chars,
            load_contract("privacy/patterns.json"),
        ]

    def publish(self, submission: Submission) -> Result:
        start = monotonic()
        try:
            result = self._publish(submission)
        except _Stopped as stopped:
            result = Result(
                submission.building,
                submission.document_id,
                stopped.status,
                stopped.reason,
                previous=self._available(submission),
            )
        _log("publish", result.reason if result.status in (Status.REFUSED, Status.BLOCKED) else None, start)
        return result

    def read(self, person: dict[str, Any], today: date, key: DocumentKey) -> PublishedDocument | None:
        """Devolve None sem dizer se o documento não existe, foi excluído ou não pode ser lido."""
        record = self._store.record(key)
        if record is None or not self._may_read(person, today, record):
            return None
        version = self._store.version(key, record.version_id)
        # Conferido de novo: uma restrição ou exclusão feita durante a leitura já vale.
        latest = self._store.record(key)
        if latest is None or not self._may_read(person, today, latest):
            return None
        # Por último: a exclusão pode ter terminado de ser removida durante a leitura.
        if version is None or not self._store.is_current(record):
            return None
        return PublishedDocument(record, version)

    def documents_for(self, person: dict[str, Any], today: date) -> tuple[Record, ...]:
        records = [record for record in self._store.records() if self._may_read(person, today, record)]
        return tuple(record for record in records if self._store.is_current(record))

    def delete(self, key: DocumentKey, now: datetime) -> bool:
        """Tira o documento das leituras. Devolve False se ele não existe."""
        return self._store.add_deletion(key, _with_zone(now))

    def undo_deletion(self, key: DocumentKey) -> bool:
        """Devolve False se não há exclusão ou se a remoção física já começou."""
        return self._store.cancel_deletion(key)

    def purge(self, now: datetime) -> tuple[DocumentKey, ...]:
        """Apaga o que foi excluído há 30 dias ou mais e devolve o que terminou de ser removido.

        O que falhar continua bloqueado e é tentado na próxima vez.
        """
        now = _with_zone(now)
        for deletion in self._store.deletions():
            if not deletion.purging and now - deletion.deleted_at >= RETENTION:
                start = monotonic()
                # Marcada antes de apagar: não dá para desfazer a exclusão de um documento pela metade.
                try:
                    self._store.start_purge(deletion)
                except Exception:
                    _log("purge", Reason.FAILED_ERASE, start)
        return self.reapply_deletions()

    def reapply_deletions(self) -> tuple[DocumentKey, ...]:
        """Termina as remoções que já começaram, inclusive do que voltou com uma cópia antiga."""
        erased: list[DocumentKey] = []
        for deletion in self._store.deletions():
            if not deletion.purging:
                continue
            start = monotonic()
            try:
                self._store.erase(deletion)
                finished = self._store.finish_purge(deletion)
            except Exception:
                _log("purge", Reason.FAILED_ERASE, start)
            else:
                if finished:
                    erased.append(deletion.key)
                    _log("purge", None, start)
        return tuple(erased)

    def _publish(self, submission: Submission) -> Result:
        key = _key(submission)
        doc_type = submission.doc_type
        is_valid_type = bool(doc_type) and has_reader(doc_type or "")
        # Antes de olhar o conteúdo: uma restrição vale mesmo que o resto do envio não entre.
        with _step(Reason.FAILED_ACCESS):
            # Lida antes de tudo: se uma remoção terminar durante o envio, ele não entra.
            life = self._store.life(key)
            current = self._store.restrict(key, doc_type if is_valid_type else None)
        with _step(Reason.FAILED_LOOKUP):
            deletions = self._store.deletions()
            records = self._store.records()
        if any(deletion.key == key for deletion in deletions):
            raise _Stopped(Status.BLOCKED, Reason.DELETED)
        if submission.repeated_id:
            raise _Stopped(Status.BLOCKED, Reason.REPEATED_ID)
        if not doc_type or not doc_type.strip():
            raise _Stopped(Status.BLOCKED, Reason.NO_TYPE)
        if not is_valid_type:
            raise _Stopped(Status.BLOCKED, Reason.TYPE_WITHOUT_READER)
        content = submission.content
        if not content:
            raise _Stopped(Status.REFUSED, Reason.NO_FILE if content is None else Refusal.EMPTY)

        content_hash = hashlib.sha256(content).hexdigest()
        if _is_deleted_content(key, content_hash, current, deletions):
            raise _Stopped(Status.BLOCKED, Reason.DELETED_CONTENT)
        with _step(Reason.FAILED_MASK):
            title = mask_personal_data(" ".join((submission.title or "").split()))
        version_id = self._version_id(key, life, content_hash, doc_type, title, submission.date)
        with _step(Reason.FAILED_LOOKUP):
            stored = self._store.version(key, version_id)
        if current is None:
            twin = _twin(key, content_hash, records)
            if twin and (twin.restrictions or twin.doc_type != doc_type):
                raise _Stopped(Status.BLOCKED, Reason.SAME_CONTENT_OTHER_TYPE)
            if twin:
                return Result(*_names(key), Status.REPEATED, Reason.SAME_CONTENT, twin)
        elif stored and current.version_id == version_id and not current.blocked and not current.restrictions:
            return Result(*_names(key), Status.UNCHANGED, record=current, version=stored)

        with _step(Reason.FAILED_READ):
            document = self._read(content)
        with _step(Reason.FAILED_MASK):
            masked = mask_document(document)
            in_title = Counter(marker for _, _, marker in find_personal_data(submission.title or ""))
        with _step(Reason.FAILED_SPLIT):
            source = DocumentSource(key.document_id, key.building, doc_type, title)
            split = split_document(masked.document, source, self._max_chunk_chars)
        with _step(Reason.FAILED_MASK):
            # Um valor cortado do seu "R$" pode parecer um CPF: na dúvida, é mascarado.
            chunks = mask_fields(split.chunks)
            version = Version(version_id, content_hash, masked.document, chunks, masked.counts + in_title)
            if mask_fields(version) != version:
                raise _Stopped(Status.REFUSED, Reason.PERSONAL_DATA_LEFT)
        record = Record(key, version_id, content_hash, doc_type, title, submission.date, life)
        try:
            with _step(Reason.FAILED_SAVE):
                self._store.add_version(key, life, version)
            with _step(Reason.FAILED_ACTIVATION):
                self._store.replace_record(record, current)
        except BaseException:
            # Uma versão antiga com o mesmo código continua guardada.
            if stored is None:
                with suppress(Exception):
                    self._store.discard_version(key, version_id)
            raise
        return Result(*_names(key), Status.PUBLISHED, record=record, version=version)

    def _version_id(
        self,
        key: DocumentKey,
        life: int,
        content_hash: str,
        doc_type: str,
        title: str,
        confirmed: date | None,
    ) -> str:
        day = confirmed.isoformat() if confirmed else None
        parts = [self._rules, key.building, key.document_id, life, content_hash, doc_type, title, day]
        return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()

    def _may_read(self, person: dict[str, Any], today: date, record: Record) -> bool:
        return not record.blocked and all(
            can_read(
                {
                    "person": person,
                    "document": {"type": doc_type, "building": record.key.building},
                    "date": today.isoformat(),
                }
            )
            for doc_type in (record.doc_type, *record.restrictions)
        )

    def _available(self, submission: Submission) -> Record | None:
        if not submission.building or not submission.document_id:
            return None
        key = DocumentKey(submission.building, submission.document_id)
        with suppress(Exception):
            record = self._store.record(key)
            if record and not record.blocked and self._store.is_current(record):
                return record
        return None


class _step:
    """Troca qualquer falha da etapa por um código, sem levar a mensagem original."""

    def __init__(self, reason: Reason) -> None:
        self._reason = reason

    def __enter__(self) -> None:
        pass

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, trace: object) -> None:
        if error is None or isinstance(error, _Stopped) or not isinstance(error, Exception):
            return
        if isinstance(error, RefusedFile):
            raise _Stopped(Status.REFUSED, error.code) from None
        if isinstance(error, DocumentDeleted):
            raise _Stopped(Status.BLOCKED, Reason.DELETED) from None
        if isinstance(error, RecordChanged):
            raise _Stopped(Status.REFUSED, Reason.CHANGED_MEANWHILE) from None
        raise _Stopped(Status.REFUSED, self._reason) from None


def _key(submission: Submission) -> DocumentKey:
    building, document_id = submission.building, submission.document_id
    if not document_id or not document_id.strip():
        raise _Stopped(Status.BLOCKED, Reason.NO_ID)
    if not building or not building.strip():
        raise _Stopped(Status.BLOCKED, Reason.NO_BUILDING)
    if any(mask_personal_data(name) != name for name in (building, document_id)):
        raise _Stopped(Status.BLOCKED, Reason.PERSONAL_DATA_IN_ID)
    return DocumentKey(building, document_id)


def _names(key: DocumentKey) -> tuple[str, str]:
    return key.building, key.document_id


def _is_deleted_content(
    key: DocumentKey, content_hash: str, current: Record | None, deletions: Sequence[Deletion]
) -> bool:
    """O conteúdo excluído não volta ao prédio com outro nome até a remoção física terminar."""
    if current and current.content_hash == content_hash:
        # Já era deste documento antes do envio: a exclusão do outro não o atinge.
        return False
    return any(d.key.building == key.building and content_hash in d.content_hashes for d in deletions)


def _twin(key: DocumentKey, content_hash: str, records: Sequence[Record]) -> Record | None:
    """Outro documento do prédio, no ar, com o mesmo conteúdo."""
    return next(
        (
            r
            for r in records
            if r.key.building == key.building and r.content_hash == content_hash and not r.blocked
        ),
        None,
    )


def _with_zone(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("The date needs a time zone")
    return moment


def _log(stage: str, reason: Reason | Refusal | None, start: float) -> None:
    event: dict[str, Any] = {
        "trace_id": str(uuid4()),
        "stage": stage,
        "result": "error" if reason else "ok",
        "duration_ms": round((monotonic() - start) * 1000),
    }
    log_event({**event, "error_code": reason.value} if reason else event)
