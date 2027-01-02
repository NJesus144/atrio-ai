"""Monta o material da resposta: os trechos encontrados, só com as regras que valem na data."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from typing import Any

from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.ingestion.library import Library, PublishedDocument
from atrio_worker.ingestion.store import DocumentKey
from atrio_worker.retrieval.rules import Change, ChangeKind, Mark, Rules

# Tipo do documento, como em `contracts/access`.
AMENDMENT = "aditivo"


class NoticeKind(StrEnum):
    REPLACED = "SUBSTITUIDA"
    REVOKED = "REVOGADA"
    SUSPENDED = "SUSPENSA"
    SUSPENSION_ENDED = "SUSPENSAO_ENCERRADA"
    # A pessoa não pode ler a mudança, ou ela não está disponível.
    UNCONFIRMED = "NAO_CONFIRMADA"
    # O texto vale hoje e muda em `start`.
    WILL_CHANGE = "VAI_MUDAR"
    # O texto só passa a valer em `start`.
    NOT_STARTED = "AINDA_NAO_VALE"
    DOUBTFUL = "VALIDADE_EM_DUVIDA"


KINDS = {
    ChangeKind.REPLACES: NoticeKind.REPLACED,
    ChangeKind.INCLUDES: NoticeKind.REPLACED,
    ChangeKind.REVOKES: NoticeKind.REVOKED,
    ChangeKind.SUSPENDS: NoticeKind.SUSPENDED,
}
LABELS = {
    NoticeKind.REPLACED: "[texto alterado por outra regra]",
    NoticeKind.REVOKED: "[texto revogado]",
    NoticeKind.SUSPENDED: "[regra suspensa de {start:%d/%m/%Y} a {end:%d/%m/%Y}]",
    NoticeKind.SUSPENSION_ENDED: "[suspensão encerrada em {end:%d/%m/%Y}]",
    NoticeKind.UNCONFIRMED: "[esta regra não pode ser confirmada]",
}


@dataclass(frozen=True)
class Notice:
    kind: NoticeKind
    # A parte do trecho a que o aviso se refere. None se ela saiu do texto.
    text: str | None = None
    start: date | None = None
    end: date | None = None
    # Trecho do material com a mudança ou a origem da dúvida.
    source: str | None = None


@dataclass(frozen=True)
class Passage:
    """Trecho pronto para a IA. Não leva o `Chunk`, que ainda tem o texto antigo."""

    id: str
    key: DocumentKey
    title: str
    section: tuple[str, ...]
    pages: tuple[int, ...]
    text: str
    notices: tuple[Notice, ...] = ()
    # Traz a mudança ou a origem da dúvida de outro trecho, e só vai junto com ele.
    attached: bool = False


@dataclass(frozen=True)
class _Finding:
    mark: Mark
    notice: Notice
    removes: bool
    attach: Chunk | None = None


class CurrentRules:
    def __init__(self, library: Library, rules: Rules) -> None:
        self._library = library
        self._rules = rules

    def build(self, person: dict[str, Any], today: date, chunks: Sequence[Chunk]) -> tuple[Passage, ...]:
        """Devolve os trechos da busca, na mesma ordem, e depois os que os completam e acompanham."""
        reading = _Reading(self._library, self._rules, person, today)
        queue = [*chunks, *reading.companions(chunks)]
        first_attached = len(queue)
        passages: dict[str, Passage] = {}
        for at, chunk in enumerate(queue):
            # Aberto de novo: o acesso ou a versão pode ter mudado depois da busca.
            document = reading.open(_key(chunk))
            if chunk.id in passages or not document or chunk not in document.version.chunks:
                continue
            findings = reading.findings(_key(chunk))
            passages[chunk.id] = _passage(chunk, document, findings, attached=at >= first_attached)
            # A lista cresce durante a leitura: o trecho acrescentado passa pelas mesmas regras.
            queue += [f.attach for f in findings if f.attach and f.mark.spans(chunk.text)]
        return tuple(passages.values())


class _Reading:
    """O que uma pessoa pode ler numa data, com cada documento aberto uma vez só."""

    def __init__(self, library: Library, rules: Rules, person: dict[str, Any], today: date) -> None:
        self._library = library
        self._rules = rules
        self._person = person
        self._today = today
        self._opened: dict[DocumentKey, PublishedDocument | None] = {}

    def open(self, key: DocumentKey) -> PublishedDocument | None:
        if key not in self._opened:
            self._opened[key] = self._rules.open(self._library, self._person, self._today, key)
        return self._opened[key]

    def companions(self, chunks: Sequence[Chunk]) -> list[Chunk]:
        """O que completa cada trecho, no mesmo documento."""
        found: dict[str, Chunk] = {}
        for chunk in chunks:
            document = self.open(_key(chunk))
            for other in document.version.chunks if document else ():
                if _completes(other, chunk):
                    found[other.id] = other
        # Os trechos da busca já estão no material.
        for chunk in chunks:
            found.pop(chunk.id, None)
        return list(found.values())

    def findings(self, key: DocumentKey) -> list[_Finding]:
        found: list[_Finding] = []
        for change in self._rules.changes:
            current = self._rules.current(change, self._today)
            if change.altered and change.altered.key == key:
                if current:
                    found.append(self._removed(change.altered, current))
                elif self._today < change.start:
                    if self._chunk(change.by):
                        found.append(_kept(change.altered, NoticeKind.WILL_CHANGE, change))
                elif self._has_hidden_end(change) or self._rules.rewrites_suspension(change):
                    found.append(self._ended(change.altered, change))
            if change.by.key == key:
                found += self._about_source(change, current)
        for rule in self._rules.doubtful:
            if rule.mark.key == key:
                origin = self._chunk(rule.origin) if rule.origin else None
                notice = Notice(NoticeKind.DOUBTFUL, rule.mark.text, source=origin.id if origin else None)
                found.append(_Finding(rule.mark, notice, False, origin))
        return found

    def _about_source(self, change: Change, current: Change | None) -> list[_Finding]:
        """O que dizer do texto que fez a mudança, para ele não parecer atual fora do seu período."""
        if current is None:
            if self._today < change.start:
                return [_kept(change.by, NoticeKind.NOT_STARTED, change)]
            return [self._ended(change.by, change)]
        if current is change:
            followers = [other for other in self._rules.changes if other.follows(change)]
            if any(self._has_hidden_end(follower) for follower in followers):
                return [_Finding(change.by, Notice(NoticeKind.UNCONFIRMED), True)]
            found = [
                _kept(change.by, NoticeKind.WILL_CHANGE, follower)
                for follower in followers
                if self._today < follower.start and self._chunk(follower.by)
                # Marcado neste documento, o texto já recebe o aviso.
                if follower.altered is None or follower.altered.key != change.by.key
            ]
            if change.kind == ChangeKind.SUSPENDS:
                found.append(_kept(change.by, NoticeKind.SUSPENDED, change))
            return found
        follower = self._rules.follower(change, self._today)
        altered = follower.altered if follower else None
        # Da suspensão substituída nada pode sobrar; das outras, sai só o que foi marcado.
        if altered and (
            altered.contains(change.by)
            or (change.kind != ChangeKind.SUSPENDS and change.by.contains(altered))
        ):
            # A mudança seguinte já marca o que saiu deste texto.
            return []
        return [self._removed(change.by, current)]

    def _ended(self, mark: Mark, suspension: Change) -> _Finding:
        if self._has_hidden_end(suspension) or not self._chunk(suspension.by):
            return _Finding(mark, Notice(NoticeKind.UNCONFIRMED), True)
        notice = Notice(NoticeKind.SUSPENSION_ENDED, start=suspension.start, end=self._last_day(suspension))
        return _Finding(mark, notice, True)

    def _has_hidden_end(self, suspension: Change) -> bool:
        """Diz se a suspensão acabou antes do prazo por uma mudança que a pessoa não pode ler."""
        follower = self._rules.follower(suspension, self._today)
        if suspension.kind != ChangeKind.SUSPENDS or suspension.end is None or follower is None:
            return False
        if self._today <= suspension.end and not self._chunk(follower.by):
            return True
        return self._has_hidden_end(follower)

    def _last_day(self, suspension: Change) -> date | None:
        """O último dia da suspensão, pelo que a pessoa pode ler."""
        follower = self._rules.follower(suspension, self._today)
        if follower is None or suspension.end is None or not self._chunk(follower.by):
            return suspension.end
        if follower.kind == ChangeKind.SUSPENDS:
            return self._last_day(follower)
        return min(suspension.end, follower.start - timedelta(days=1))

    def _removed(self, mark: Mark, current: Change) -> _Finding:
        source = self._chunk(current.by)
        if source is None:
            return _Finding(mark, Notice(NoticeKind.UNCONFIRMED), True)
        end = current.end if current.kind == ChangeKind.SUSPENDS else None
        notice = Notice(KINDS[current.kind], start=current.start, end=end, source=source.id)
        return _Finding(mark, notice, True, source)

    def _chunk(self, mark: Mark) -> Chunk | None:
        document = self.open(mark.key)
        chunks = document.version.chunks if document else ()
        return next((chunk for chunk in chunks if mark.spans(chunk.text)), None)


def _completes(other: Chunk, chunk: Chunk) -> bool:
    if not chunk.section:
        # A abertura ou a assinatura diz que o contrato mudou, mas não o que mudou.
        return chunk.doc_type == AMENDMENT and bool(other.section)
    return other.section == chunk.section and abs(other.order - chunk.order) == 1


def _kept(mark: Mark, kind: NoticeKind, change: Change) -> _Finding:
    end = change.end if change.kind == ChangeKind.SUSPENDS else None
    return _Finding(mark, Notice(kind, mark.text, change.start, end), False)


def _passage(
    chunk: Chunk, document: PublishedDocument, findings: Sequence[_Finding], attached: bool
) -> Passage:
    removed = [finding for finding in findings if finding.removes]
    gone = [span for finding in removed for span in finding.mark.spans(chunk.text)]
    notices: list[Notice] = []
    for finding in findings:
        for start, end in finding.mark.spans(chunk.text):
            notice = finding.notice
            if any(start < other_end and other_start < end for other_start, other_end in gone):
                notice = Notice(notice.kind, None, notice.start, notice.end, notice.source)
            notices.append(notice)
    return Passage(
        id=chunk.id,
        key=_key(chunk),
        title=document.record.title,
        section=chunk.section,
        pages=chunk.pages,
        text=_redact(chunk.text, removed),
        notices=tuple(dict.fromkeys(notices)),
        attached=attached,
    )


def _redact(text: str, removed: Sequence[_Finding]) -> str:
    spans = sorted(
        (*span, LABELS[finding.notice.kind].format(start=finding.notice.start, end=finding.notice.end))
        for finding in removed
        for span in finding.mark.spans(text)
    )
    parts: list[str] = []
    position = 0
    for start, end, label in spans:
        kept = text[position:start]
        if kept.strip() or parts[-1:] != [label]:
            parts += [kept, label]
        position = max(position, end)
    return "".join([*parts, text[position:]])


def _key(chunk: Chunk) -> DocumentKey:
    return DocumentKey(chunk.building, chunk.document_id)
