"""Mudanças e dúvidas confirmadas por uma pessoa, guardadas à parte dos documentos."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from functools import cache, cached_property
from itertools import permutations
from typing import Any

from atrio_worker.ingestion.library import Library, PublishedDocument
from atrio_worker.ingestion.store import DocumentKey, Version


class InvalidRule(ValueError):
    pass


class ChangeKind(StrEnum):
    REPLACES = "substitui"
    INCLUDES = "inclui"
    REVOKES = "revoga"
    SUSPENDS = "suspende"


@dataclass(frozen=True)
class Mark:
    """Cópia literal de um texto do documento. Só a divisão das linhas pode ser diferente."""

    key: DocumentKey
    text: str

    def spans(self, text: str) -> list[tuple[int, int]]:
        return [match.span() for match in _pattern(self.text).finditer(text)]

    def contains(self, other: "Mark") -> bool:
        return self.key == other.key and bool(other.spans(self.text))

    def may_cross(self, other: "Mark") -> bool:
        """Diz se o fim de um texto é igual ao começo do outro, sem um estar contido no outro."""
        if self.key != other.key or _touch(self, other):
            return False
        one, two = re.findall(r"\w+", self.text), re.findall(r"\w+", other.text)
        return any(
            first[-size:] == second[:size]
            for first, second in ((one, two), (two, one))
            for size in range(1, min(len(one), len(two)) + 1)
        )

    def is_linked(self, version: Version) -> bool:
        # Um título acompanha outros trechos, que ficariam sem o aviso.
        titles = [title for chunk in version.chunks for title in (chunk.document_title, *chunk.section)]
        if any(self.spans(title) for title in titles):
            return False
        bodies = [
            "".join(part.separator + part.text for part in chunk.parts if not part.in_section)
            for chunk in version.chunks
        ]
        # Repetido, não dá para saber qual dos textos a pessoa marcou.
        return all(
            sum(len(self.spans(text)) for text in texts) == 1
            for texts in (bodies, [chunk.text for chunk in version.chunks])
        )


@cache
def _pattern(text: str) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)" + r"\s+".join(map(re.escape, text.split())) + r"(?!\w)")


@dataclass(frozen=True)
class Change:
    id: str
    kind: ChangeKind
    # None só em `inclui`.
    altered: Mark | None
    by: Mark
    start: date
    # Só a suspensão termina: o fim das outras diz apenas quando a mudança seguinte começou.
    end: date | None = None
    replaces: str | None = None

    def __post_init__(self) -> None:
        if (self.altered is None) != (self.kind == ChangeKind.INCLUDES):
            raise InvalidRule(self.id)
        if self.kind == ChangeKind.SUSPENDS and (self.end is None or self.end < self.start):
            raise InvalidRule(self.id)

    def covers(self, today: date) -> bool:
        if self.kind == ChangeKind.SUSPENDS and self.end and today > self.end:
            return False
        return self.start <= today

    def follows(self, other: "Change") -> bool:
        if self.start <= other.start:
            return False
        if self.replaces == other.id:
            return True
        if self.altered is None:
            return False
        if other.kind == ChangeKind.SUSPENDS:
            return self.kind == ChangeKind.REVOKES and self.altered.contains(other.by)
        return self.kind != ChangeKind.SUSPENDS and self.altered == other.altered

    def targets(self, other: "Change") -> bool:
        return self.follows(other) or _touch(self.altered, other.by)


def _touch(one: Mark | None, other: Mark | None) -> bool:
    return one is not None and other is not None and (one.contains(other) or other.contains(one))


def _split(one: Change, other: Change, previous: Change) -> bool:
    """Diz se as duas mudam, para sempre, partes diferentes do texto da mesma mudança anterior."""
    return all(
        change.kind != ChangeKind.SUSPENDS and change.altered and change.altered.key == previous.by.key
        for change in (one, other)
    )


@dataclass(frozen=True)
class _Crossing:
    one: Mark
    other: Mark
    # Os textos novos das duas sequências: se elas se cruzam, nenhum deles é certo.
    sources: tuple[Mark, ...]

    @property
    def documents(self) -> set[DocumentKey]:
        return {self.one.key, *(mark.key for mark in self.sources)}

    def is_apart(self, version: Version) -> bool:
        return (
            self.one.is_linked(version)
            and self.other.is_linked(version)
            and not any(
                start < other_end and other_start < end
                for chunk in version.chunks
                for start, end in self.one.spans(chunk.text)
                for other_start, other_end in self.other.spans(chunk.text)
            )
        )


@dataclass(frozen=True)
class DoubtfulRule:
    mark: Mark
    origin: Mark | None = None


@dataclass(frozen=True)
class Rules:
    changes: tuple[Change, ...] = ()
    doubtful: tuple[DoubtfulRule, ...] = ()

    def __post_init__(self) -> None:
        by_id = {change.id: change for change in self.changes}
        if len(by_id) != len(self.changes):
            raise InvalidRule("repeated id")
        for change in self.changes:
            previous = by_id.get(change.replaces or "")
            if change.replaces is not None and previous is None:
                raise InvalidRule(f"{change.id}: {change.replaces} não existe ou não foi confirmada")
            if previous and not change.follows(previous):
                raise InvalidRule(f"{change.id}: precisa começar depois de {previous.id}")
        # Nesta ordem: as outras conferências contam com cada mudança vir depois do texto que ela altera.
        for refuses in (self._comes_too_early, self._is_unclear, self._competes):
            for change, other in permutations(self.changes, 2):
                if refuses(change, other):
                    raise InvalidRule(
                        f"{other.id} e {change.id}: mexem na mesma regra, sem deixar claro qual vale"
                    )

    @staticmethod
    def _comes_too_early(change: Change, other: Change) -> bool:
        return _touch(change.altered, other.by) and change.start <= other.start

    def _is_unclear(self, change: Change, other: Change) -> bool:
        """Diz se `change` mexe numa revogação ou suspensão sem deixar claro o que volta a valer."""
        if other.kind == ChangeKind.REVOKES:
            ended_suspension = any(
                other.targets(previous) for previous in self.changes if previous.kind == ChangeKind.SUSPENDS
            )
            unclear_kind = change.kind in (ChangeKind.REVOKES, ChangeKind.SUSPENDS)
            return change.targets(other) and (unclear_kind or ended_suspension)
        if other.kind != ChangeKind.SUSPENDS:
            return False
        in_source = change.altered is not None and change.altered.key == other.by.key
        over_rule = _touch(change.altered, other.altered)
        if change.follows(other):
            return not {
                ChangeKind.REVOKES: in_source,
                ChangeKind.SUSPENDS: in_source or over_rule,
                ChangeKind.REPLACES: over_rule,
                ChangeKind.INCLUDES: False,
            }[change.kind]
        if _touch(change.altered, other.by):
            return True
        # Outro texto da mesma ata, que pode ser o resto da suspensão.
        known = any(change.targets(another) for another in self.changes)
        return in_source and not known and other.covers(max(change.start, other.start))

    def _competes(self, change: Change, other: Change) -> bool:
        """Diz se as duas mudam a mesma regra ao mesmo tempo, sem que uma siga a outra."""
        same_rule = any(
            _touch(one.altered, two.altered)
            or any(
                one.targets(previous) and two.targets(previous) and not _split(one, two, previous)
                for previous in self.changes
            )
            for one in self._renewed(change)
            for two in self._renewed(other)
        )
        return same_rule and self._coincide(change, other) and not self._in_sequence(change, other)

    def _renewed(self, change: Change) -> tuple[Change, ...]:
        """A mudança e, se ela renova uma suspensão, as anteriores: todas suspendem a mesma regra."""
        previous = next((other for other in self.changes if other.id == change.replaces), None)
        if previous and change.kind == previous.kind == ChangeKind.SUSPENDS:
            return (change, *self._renewed(previous))
        return (change,)

    def _coincide(self, one: Change, other: Change) -> bool:
        return one.start <= self._last_day(other) and other.start <= self._last_day(one)

    def _last_day(self, change: Change) -> date:
        if change.kind != ChangeKind.SUSPENDS or change.end is None:
            return date.max
        followers = [other.start - timedelta(days=1) for other in self.changes if other.follows(change)]
        return min([change.end, *followers])

    def _in_sequence(self, one: Change, other: Change) -> bool:
        return self._comes_from(one, other) or self._comes_from(other, one)

    def _comes_from(self, change: Change, origin: Change) -> bool:
        return change is origin or any(
            change.targets(previous) and self._comes_from(previous, origin) for previous in self.changes
        )

    @cached_property
    def _crossings(self) -> tuple[_Crossing, ...]:
        """Textos que talvez se cruzem só em parte no documento, em mudanças sem ligação."""
        return tuple(
            _Crossing(
                renewed.altered,
                mark,
                tuple(
                    relative.by
                    for relative in self.changes
                    if self._in_sequence(relative, change) or self._in_sequence(relative, other)
                ),
            )
            for change, other in permutations(self.changes, 2)
            for renewed in self._renewed(change)
            for mark in (*(two.altered for two in self._renewed(other)), other.by)
            if renewed.altered and mark and renewed.altered.may_cross(mark)
            if not self._in_sequence(change, other)
            if mark == other.by or self._coincide(change, other)
        )

    def marks(self) -> tuple[Mark, ...]:
        pairs = [(change.altered, change.by) for change in self.changes]
        pairs += [(rule.origin, rule.mark) for rule in self.doubtful]
        return tuple(dict.fromkeys(mark for pair in pairs for mark in pair if mark))

    def open(
        self, library: Library, person: dict[str, Any], today: date, key: DocumentKey
    ) -> PublishedDocument | None:
        """Devolve None se a pessoa não pode ler o documento ou se ele perdeu um texto marcado."""
        document = library.read(person, today, key)
        if document is None or not all(
            mark.is_linked(document.version) for mark in self.marks() if mark.key == key
        ):
            return None
        for crossing in self._crossings:
            if key in crossing.documents:
                altered = library.read(person, today, crossing.one.key)
                # Sem poder conferir as posições, a dúvida continua.
                if altered is None or not crossing.is_apart(altered.version):
                    return None
        return document

    def lost(self, versions: Mapping[DocumentKey, Version]) -> tuple[Mark, ...]:
        """Os textos marcados que deixam um documento fora da busca."""
        lost = [
            mark
            for mark in self.marks()
            if mark.key not in versions or not mark.is_linked(versions[mark.key])
        ]
        for crossing in self._crossings:
            version = versions.get(crossing.one.key)
            if version is None or not crossing.is_apart(version):
                lost += [crossing.one, crossing.other, *crossing.sources]
        return tuple(dict.fromkeys(lost))

    def rewrites_suspension(self, change: Change) -> bool:
        """Diz se a mudança alterou o texto de uma suspensão, e não a regra suspensa."""
        previous = next((other for other in self.changes if other.id == change.replaces), None)
        return (
            previous is not None
            and previous.kind == ChangeKind.SUSPENDS
            and not _touch(change.altered, previous.altered)
        )

    def follower(self, change: Change, today: date) -> Change | None:
        """A mudança que tomou o lugar desta. A suspensão substituída não volta, mesmo que a outra termine."""
        later = [
            other
            for other in self.changes
            if other.follows(change)
            and other.start <= today
            and (change.kind == ChangeKind.SUSPENDS or self.current(other, today))
        ]
        return max(later, key=lambda other: other.start, default=None)

    def current(self, change: Change, today: date) -> Change | None:
        """A última mudança em vigor da sequência, ou None se o texto original vale."""
        follower = self.follower(change, today)
        if follower and change.kind == ChangeKind.SUSPENDS and follower.kind == ChangeKind.REVOKES:
            # Revogada a suspensão, a regra suspensa volta.
            return None
        if follower:
            return self.current(follower, today)
        return change if change.covers(today) else None
