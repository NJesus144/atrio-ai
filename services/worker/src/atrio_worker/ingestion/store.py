"""Onde os documentos ficam guardados. A versão em memória serve aos testes e ao comando local."""

import threading
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Protocol

from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.ingestion.document import Document


@dataclass(frozen=True, order=True)
class DocumentKey:
    building: str
    document_id: str


@dataclass(frozen=True)
class Version:
    """Conteúdo já mascarado."""

    id: str
    content_hash: str
    document: Document
    chunks: tuple[Chunk, ...]
    masked: Counter[str]


@dataclass(frozen=True)
class Record:
    """O que vale agora para o documento. Trocar o registro troca a versão, o tipo e o acesso de uma vez."""

    key: DocumentKey
    version_id: str
    content_hash: str
    doc_type: str
    title: str
    date: date | None
    # Tipos pedidos em envios que ainda não entraram: só lê quem pode ler todos eles e `doc_type`.
    restrictions: frozenset[str] = frozenset()
    # Fica guardado, mas ninguém lê.
    blocked: bool = False


@dataclass(frozen=True)
class Deletion:
    key: DocumentKey
    deleted_at: datetime
    # De todas as versões: o mesmo conteúdo não volta com outro nome.
    content_hashes: frozenset[str]
    # A remoção física começou e não pode mais ser desfeita.
    purged: bool = False


@dataclass(frozen=True)
class Backup:
    """Cópia dos documentos. A lista de exclusões não faz parte dela e nunca volta no tempo."""

    records: dict[DocumentKey, Record]
    versions: dict[DocumentKey, dict[str, Version]]


class DocumentDeleted(Exception):
    pass


class RecordChanged(Exception):
    pass


class DocumentStore(Protocol):
    """Cada método acontece inteiro ou não acontece."""

    def record(self, key: DocumentKey) -> Record | None: ...

    def records(self) -> tuple[Record, ...]: ...

    def restrict(self, key: DocumentKey, doc_type: str | None) -> Record | None:
        """Soma o tipo às restrições, ou bloqueia se for None, e devolve o registro. Nunca amplia o acesso."""
        ...

    def version(self, key: DocumentKey, version_id: str) -> Version | None: ...

    def add_version(self, key: DocumentKey, version: Version) -> None:
        """Guarda sem mostrar. Lança `DocumentDeleted` se o documento foi excluído."""
        ...

    def discard_version(self, key: DocumentKey, version_id: str) -> None:
        """Apaga a versão, a não ser que seja a atual."""
        ...

    def replace_record(self, record: Record, expected: Record | None) -> None:
        """Lança `DocumentDeleted`, ou `RecordChanged` se o registro atual não é `expected`."""
        ...

    def deletions(self) -> tuple[Deletion, ...]: ...

    def add_deletion(self, key: DocumentKey, deleted_at: datetime) -> bool:
        """Devolve False se o documento não existe. Uma exclusão que já existe não muda."""
        ...

    def cancel_deletion(self, key: DocumentKey) -> bool:
        """Devolve False se não há exclusão ou se a remoção física já começou."""
        ...

    def mark_purged(self, deletion: Deletion) -> bool:
        """Devolve False se a exclusão foi desfeita ou refeita nesse meio-tempo."""
        ...

    def holds(self, key: DocumentKey) -> bool:
        """Diz se resta o registro ou alguma versão, mesmo que ninguém possa ler."""
        ...

    def erase(self, key: DocumentKey) -> None:
        """Apaga o registro e todas as versões."""
        ...


class MemoryStore:
    def __init__(self) -> None:
        self._records: dict[DocumentKey, Record] = {}
        self._versions: dict[DocumentKey, dict[str, Version]] = {}
        self._deletions: dict[DocumentKey, Deletion] = {}
        self._lock = threading.Lock()

    def record(self, key: DocumentKey) -> Record | None:
        return self._records.get(key)

    def records(self) -> tuple[Record, ...]:
        with self._lock:
            return tuple(self._records[key] for key in sorted(self._records))

    def restrict(self, key: DocumentKey, doc_type: str | None) -> Record | None:
        with self._lock:
            record = self._records.get(key)
            if record is None:
                return None
            if doc_type is None:
                record = replace(record, blocked=True)
            elif doc_type != record.doc_type:
                record = replace(record, restrictions=record.restrictions | {doc_type})
            self._records[key] = record
            return record

    def version(self, key: DocumentKey, version_id: str) -> Version | None:
        with self._lock:
            return self._versions.get(key, {}).get(version_id)

    def add_version(self, key: DocumentKey, version: Version) -> None:
        with self._lock:
            if key in self._deletions:
                raise DocumentDeleted
            self._versions.setdefault(key, {})[version.id] = version

    def discard_version(self, key: DocumentKey, version_id: str) -> None:
        with self._lock:
            record = self._records.get(key)
            versions = self._versions.get(key, {})
            if record is None or record.version_id != version_id:
                versions.pop(version_id, None)
            if not versions:
                self._versions.pop(key, None)

    def replace_record(self, record: Record, expected: Record | None) -> None:
        with self._lock:
            if record.key in self._deletions:
                raise DocumentDeleted
            if self._records.get(record.key) != expected:
                raise RecordChanged
            self._records[record.key] = record

    def deletions(self) -> tuple[Deletion, ...]:
        with self._lock:
            return tuple(self._deletions[key] for key in sorted(self._deletions))

    def add_deletion(self, key: DocumentKey, deleted_at: datetime) -> bool:
        with self._lock:
            if key in self._deletions:
                return True
            versions = self._versions.get(key, {})
            if key not in self._records and not versions:
                return False
            hashes = frozenset(version.content_hash for version in versions.values())
            self._deletions[key] = Deletion(key, deleted_at, hashes)
            return True

    def cancel_deletion(self, key: DocumentKey) -> bool:
        with self._lock:
            deletion = self._deletions.get(key)
            if deletion is None or deletion.purged:
                return False
            del self._deletions[key]
            return True

    def mark_purged(self, deletion: Deletion) -> bool:
        with self._lock:
            if self._deletions.get(deletion.key) != deletion:
                return False
            self._deletions[deletion.key] = replace(deletion, purged=True)
            return True

    def holds(self, key: DocumentKey) -> bool:
        with self._lock:
            return key in self._records or key in self._versions

    def erase(self, key: DocumentKey) -> None:
        with self._lock:
            self._records.pop(key, None)
            self._versions.pop(key, None)

    def backup(self) -> Backup:
        with self._lock:
            versions = {key: dict(versions) for key, versions in self._versions.items()}
            return Backup(dict(self._records), versions)

    def restore(self, backup: Backup) -> None:
        with self._lock:
            self._records = dict(backup.records)
            self._versions = {key: dict(versions) for key, versions in backup.versions.items()}
