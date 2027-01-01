import io
import itertools
import json
import re
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import fields, is_dataclass, replace
from datetime import UTC, date, datetime, timedelta
from functools import cache
from typing import Any, cast

import pytest
from test_ingestion import lines, make_pdf, table
from test_masking import ORDINARY

from atrio_worker.access import can_read
from atrio_worker.contracts import Contract, load_contract
from atrio_worker.ingestion import Block, Chunk, Document, Page, Part, Refusal, RefusedFile
from atrio_worker.ingestion import library as library_module
from atrio_worker.ingestion.library import Library, Reason, Result, Status, Submission
from atrio_worker.ingestion.masking import mask_fields
from atrio_worker.ingestion.store import Backup, Deletion, DocumentKey, MemoryStore, Record, Version

TODAY = date(2026, 12, 28)
NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)
KEY = DocumentKey("aurora", "doc")
CORRUPTED = "corrompido"
POLICY = load_contract("access/policy.json")["profiles"]
PROFILES = list(POLICY)
CONTENT_MARK = "segredo-do-arquivo"


def fake_read(content: bytes) -> Document:
    """O conteúdo do teste é o próprio texto."""
    text = content.decode()
    if text == CORRUPTED:
        raise RefusedFile(Refusal.CORRUPTED)
    return Document("hash", (Page(1, text),), (Block("text", text, 1, 0),), ())


def person(profile: str, *buildings: str) -> dict[str, Any]:
    links = [{"building": building, "start": "2020-01-01", "end": None} for building in buildings]
    return {"profile": profile, "active": True, "links": links}


DIRECTOR = person("diretoria")
RESIDENT = person("morador", "aurora")


def submission(content: str | bytes | None = "Primeira versão.", **changes: Any) -> Submission:
    encoded = content.encode() if isinstance(content, str) else content
    return replace(Submission("aurora", "doc", "ata", "Ata", date(2026, 1, 2), encoded), **changes)


def make(store: MemoryStore | None = None) -> tuple[Library, MemoryStore]:
    store = store or MemoryStore()
    return Library(store, 2000, fake_read), store


def text_of(library: Library, key: DocumentKey = KEY, who: dict[str, Any] = DIRECTOR) -> str | None:
    found = library.read(who, TODAY, key)
    return "\n".join(chunk.text for chunk in found.version.chunks) if found else None


def state(store: MemoryStore) -> object:
    return store.backup(), store.deletions()


def test_publishes_a_document_with_its_chunks() -> None:
    library, _ = make()
    result = library.publish(submission())
    assert result.status == Status.PUBLISHED
    assert text_of(library) == "Primeira versão."
    assert [record.key for record in library.documents_for(DIRECTOR, TODAY)] == [KEY]


def test_the_same_submission_again_changes_nothing() -> None:
    library, store = make()
    first = library.publish(submission())
    before = state(store)
    again = library.publish(submission())
    assert again.status == Status.UNCHANGED
    assert again.version == first.version
    assert state(store) == before


def test_the_same_content_in_another_building_has_its_own_access() -> None:
    library, _ = make()
    library.publish(submission())
    other = library.publish(submission(building="ipes", doc_type="contrato"))
    key = DocumentKey("ipes", "doc")
    assert other.status == Status.PUBLISHED
    assert text_of(library, KEY, RESIDENT) == "Primeira versão."
    assert text_of(library, key, RESIDENT) is None
    assert text_of(library, key, person("morador", "ipes")) is None
    assert text_of(library, key, person("sindico", "ipes")) == "Primeira versão."
    assert text_of(library, KEY, person("sindico", "ipes")) is None


def test_the_same_content_under_another_name_is_not_published_twice() -> None:
    library, store = make()
    library.publish(submission())
    before = state(store)
    result = library.publish(submission(document_id="copia"))
    assert (result.status, result.reason) == (Status.REPEATED, Reason.SAME_CONTENT)
    assert result.record and result.record.key == KEY
    restricted = library.publish(submission(document_id="copia", doc_type="ata_restrita"))
    assert (restricted.status, restricted.reason) == (Status.BLOCKED, Reason.SAME_CONTENT_OTHER_TYPE)
    assert state(store) == before


def test_new_content_replaces_the_previous_version() -> None:
    library, _ = make()
    library.publish(submission())
    assert library.publish(submission("Segunda versão.")).status == Status.PUBLISHED
    assert text_of(library) == "Segunda versão."
    assert len(library.documents_for(DIRECTOR, TODAY)) == 1
    library.publish(submission())
    assert text_of(library) == "Primeira versão."


def test_a_new_type_changes_the_access_even_with_the_same_content() -> None:
    library, _ = make()
    library.publish(submission())
    assert text_of(library, who=RESIDENT) is not None
    assert library.publish(submission(doc_type="ata_restrita")).status == Status.PUBLISHED
    assert text_of(library, who=RESIDENT) is None
    assert text_of(library, who=DIRECTOR) is not None


def test_the_deletion_of_another_document_does_not_reach_one_on_air() -> None:
    library, store = make()
    other = DocumentKey("aurora", "outro")
    library.publish(submission(document_id="outro"))
    library.publish(submission("Segunda versão.", document_id="outro"))
    library.publish(submission())
    library.delete(other, NOW)
    before = state(store)
    assert library.publish(submission()).status == Status.UNCHANGED
    assert state(store) == before
    assert library.publish(submission(doc_type="ata_restrita")).status == Status.PUBLISHED
    assert text_of(library, who=RESIDENT) is None
    assert library.publish(submission(doc_type=None)).reason == Reason.NO_TYPE
    assert text_of(library) is None


@pytest.mark.parametrize("content", [None, "", CORRUPTED])
def test_a_restriction_holds_even_if_the_content_does_not_enter(content: str | None) -> None:
    library, _ = make()
    library.publish(submission())
    result = library.publish(submission(content, doc_type="ata_restrita"))
    assert result.status == Status.REFUSED
    assert result.previous and result.previous.restrictions == {"ata_restrita"}
    assert text_of(library, who=RESIDENT) is None
    assert text_of(library) == "Primeira versão."
    assert library.publish(submission()).status == Status.PUBLISHED
    assert text_of(library, who=RESIDENT) == "Primeira versão."


def test_a_wider_type_waits_for_the_new_version() -> None:
    library, _ = make()
    library.publish(submission(doc_type="ata_restrita"))
    library.publish(submission(CORRUPTED, doc_type="ata"))
    assert text_of(library, who=RESIDENT) is None
    assert text_of(library) == "Primeira versão."


def test_types_with_different_readers_leave_only_the_common_ones() -> None:
    library, _ = make()
    library.publish(submission(doc_type="procedimento"))
    library.publish(submission(CORRUPTED, doc_type="laudo"))
    readers = {name for name in PROFILES if text_of(library, who=person(name, "aurora"))}
    assert readers == {"gerente", "diretoria"}


def test_a_repeated_name_restricts_the_document_on_air() -> None:
    library, _ = make()
    library.publish(submission())
    result = library.publish(submission("Segunda versão.", doc_type="ata_restrita", repeated_id=True))
    assert (result.status, result.reason) == (Status.BLOCKED, Reason.REPEATED_ID)
    assert result.previous
    assert text_of(library, who=RESIDENT) is None
    assert text_of(library) == "Primeira versão."


def test_a_restriction_made_during_a_read_already_counts(monkeypatch: pytest.MonkeyPatch) -> None:
    library, store = make()
    library.publish(submission())
    real = store.version

    def version(key: DocumentKey, version_id: str) -> Version | None:
        store.restrict(key, "ata_restrita")
        return real(key, version_id)

    monkeypatch.setattr(store, "version", version)
    assert text_of(library, who=RESIDENT) is None


def test_the_content_of_a_blocked_document_can_enter_with_another_name() -> None:
    library, _ = make()
    library.publish(submission(document_id="bloqueado"))
    library.publish(submission(document_id="bloqueado", doc_type=None))
    assert library.publish(submission()).status == Status.PUBLISHED
    assert text_of(library) == "Primeira versão."


def test_an_existing_document_takes_content_equal_to_another() -> None:
    library, _ = make()
    library.publish(submission(document_id="outro"))
    library.publish(submission("Versão antiga."))
    assert library.publish(submission()).status == Status.PUBLISHED
    assert text_of(library) == "Primeira versão."


@pytest.mark.parametrize("profile", PROFILES)
@pytest.mark.parametrize(
    "doc_type", ["convencao", "ata", "ata_restrita", "contrato", "apolice", "procedimento"]
)
def test_reads_follow_the_access_contract(profile: str, doc_type: str) -> None:
    library, _ = make()
    library.publish(submission(doc_type=doc_type))
    rule = POLICY[profile]
    for building in ("aurora", "ipes"):
        allowed = doc_type in rule["document_types"] and (
            rule["buildings"] == "all" or (rule["buildings"] == "linked" and building == "aurora")
        )
        who = person(profile, building)
        assert (text_of(library, who=who) is not None) == allowed
        assert bool(library.documents_for(who, TODAY)) == allowed
    assert text_of(library, who={**person(profile, "aurora"), "active": False}) is None


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"repeated_id": True}, Reason.REPEATED_ID),
        ({"building": None}, Reason.NO_BUILDING),
        ({"building": " "}, Reason.NO_BUILDING),
        ({"document_id": None}, Reason.NO_ID),
        ({"doc_type": None}, Reason.NO_TYPE),
        ({"doc_type": ""}, Reason.NO_TYPE),
        ({"doc_type": " "}, Reason.NO_TYPE),
        ({"doc_type": "boleto"}, Reason.TYPE_WITHOUT_READER),
        ({"doc_type": "Ata"}, Reason.TYPE_WITHOUT_READER),
        ({"document_id": "cadastro 123.456.789-00"}, Reason.PERSONAL_DATA_IN_ID),
    ],
)
def test_blocks_without_a_defined_access(changes: dict[str, Any], reason: Reason) -> None:
    library, store = make()
    result = library.publish(submission(**changes))
    assert (result.status, result.reason) == (Status.BLOCKED, reason)
    assert store.records() == ()
    assert all(library.documents_for(person(name, "aurora"), TODAY) == () for name in PROFILES)


@pytest.mark.parametrize("doc_type", [None, "boleto"])
def test_a_document_that_loses_its_type_stops_being_read(doc_type: str | None) -> None:
    library, _ = make()
    library.publish(submission())
    result = library.publish(submission("Segunda versão.", doc_type=doc_type))
    assert (result.status, result.previous) == (Status.BLOCKED, None)
    for profile in PROFILES:
        assert text_of(library, who=person(profile, "aurora")) is None
        assert library.documents_for(person(profile, "aurora"), TODAY) == ()
    assert library.publish(submission()).status == Status.PUBLISHED
    assert text_of(library) == "Primeira versão."


class FailingStore(MemoryStore):
    """Falha no método escolhido, antes ou depois de fazer o que ele faz."""

    def __init__(self) -> None:
        super().__init__()
        self.failing: str | None = None
        self.after = False
        self.observe: Callable[[], None] = lambda: None

    def _run[T](self, name: str, action: Callable[[], T]) -> T:
        self.observe()
        if self.failing == name and not self.after:
            raise OSError(CONTENT_MARK)
        result = action()
        self.observe()
        if self.failing == name:
            raise OSError(CONTENT_MARK)
        return result

    def restrict(self, key: DocumentKey, doc_type: str | None) -> Record | None:
        return self._run("restrict", lambda: super(FailingStore, self).restrict(key, doc_type))

    def records(self) -> tuple[Record, ...]:
        return self._run("records", lambda: super(FailingStore, self).records())

    def add_version(self, key: DocumentKey, life: int, version: Version) -> None:
        self._run("add_version", lambda: super(FailingStore, self).add_version(key, life, version))

    def replace_record(self, record: Record, expected: Record | None) -> None:
        self._run("replace_record", lambda: super(FailingStore, self).replace_record(record, expected))

    def start_purge(self, deletion: Deletion) -> bool:
        return self._run("start_purge", lambda: super(FailingStore, self).start_purge(deletion))

    def erase(self, deletion: Deletion) -> None:
        self._run("erase", lambda: super(FailingStore, self).erase(deletion))

    def finish_purge(self, deletion: Deletion) -> bool:
        return self._run("finish_purge", lambda: super(FailingStore, self).finish_purge(deletion))


def broken(*_: object) -> Any:
    raise ValueError(CONTENT_MARK)


def refused(*_: object) -> Any:
    raise RefusedFile(Refusal.CORRUPTED)


STEPS: dict[str, tuple[Reason | Refusal, Callable[[pytest.MonkeyPatch, Library, FailingStore], None]]] = {
    "access": (Reason.FAILED_ACCESS, lambda patch, _, store: patch.setattr(store, "failing", "restrict")),
    "lookup": (Reason.FAILED_LOOKUP, lambda patch, _, store: patch.setattr(store, "failing", "records")),
    "read": (Reason.FAILED_READ, lambda patch, library, store: patch.setattr(library, "_read", broken)),
    "refused file": (
        Refusal.CORRUPTED,
        lambda patch, library, store: patch.setattr(library, "_read", refused),
    ),
    "mask": (
        Reason.FAILED_MASK,
        lambda patch, library, store: patch.setattr(library_module, "mask_document", broken),
    ),
    "split": (
        Reason.FAILED_SPLIT,
        lambda patch, library, store: patch.setattr(library_module, "split_document", broken),
    ),
    "save": (Reason.FAILED_SAVE, lambda patch, _, store: patch.setattr(store, "failing", "add_version")),
    "activate": (
        Reason.FAILED_ACTIVATION,
        lambda patch, _, store: patch.setattr(store, "failing", "replace_record"),
    ),
}


@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("has_previous", [True, False])
def test_a_failure_in_any_step_keeps_the_previous_version(
    step: str, has_previous: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    store = FailingStore()
    library, _ = make(store)
    if has_previous:
        library.publish(submission())
    before = state(store)
    reason, fail = STEPS[step]
    with monkeypatch.context() as patch:
        fail(patch, library, store)
        result = library.publish(submission("Segunda versão."))
        assert (result.status, result.reason) == (Status.REFUSED, reason)
        assert result.previous == (store.record(KEY) if has_previous else None)
    assert state(store) == before
    assert text_of(library) == ("Primeira versão." if has_previous else None)
    assert CONTENT_MARK not in str(capsys.readouterr()) + repr(result)
    assert library.publish(submission("Segunda versão.")).status == Status.PUBLISHED
    assert text_of(library) == "Segunda versão."


@pytest.mark.parametrize(
    ("method", "expected"), [("add_version", "Primeira versão."), ("replace_record", "Segunda versão.")]
)
def test_an_answer_lost_after_the_write_never_leaves_half_a_document(method: str, expected: str) -> None:
    store = FailingStore()
    library, _ = make(store)
    library.publish(submission())
    store.failing, store.after = method, True
    assert library.publish(submission("Segunda versão.")).status == Status.REFUSED
    store.failing = None
    assert text_of(library) == expected
    assert library.publish(submission("Segunda versão.")).status in (Status.PUBLISHED, Status.UNCHANGED)
    assert text_of(library) == "Segunda versão."


def test_a_failed_return_to_an_old_version_keeps_it_stored() -> None:
    store = FailingStore()
    library, _ = make(store)
    library.publish(submission())
    library.publish(submission("Segunda versão."))
    before = state(store)
    store.failing = "replace_record"
    library.publish(submission())
    assert state(store) == before


def readers_of(library: Library, key: DocumentKey) -> dict[str, str]:
    """Quem lê o documento agora, e o texto que recebe."""
    found = {name: text_of(library, key, person(name, "aurora")) for name in PROFILES}
    return {name: text for name, text in found.items() if text is not None}


@cache
def read_rule_once(request: str) -> bool:
    return can_read(json.loads(request))


def ask_once(request: dict[str, Any]) -> bool:
    return read_rule_once(json.dumps(request))


def watch(library: Library, seen: list[dict[str, str]]) -> Callable[[], None]:
    return lambda: seen.append(readers_of(library, KEY))


def allowed(doc_type: str | None) -> set[str]:
    return {name for name, rule in POLICY.items() if doc_type in rule["document_types"]}


OLD = "Texto antigo."
CONTENTS = {
    "same": OLD,
    "new": "Texto novo.",
    "of a published one": "Texto do publicado.",
    "of a blocked one": "Texto do bloqueado.",
    "of a deleted one": "Texto do excluído.",
    "missing": None,
    "corrupted": CORRUPTED,
}
OTHERS = {name: DocumentKey("aurora", name) for name in ("publicado", "bloqueado", "excluído")}
# "contrato" fica entre os dois: "aditivo" tem os mesmos leitores; "procedimento", menos; "ata", mais.
NEW_TYPES = ["contrato", "aditivo", "apolice", "procedimento", "ata", None, "boleto"]
FAILURES = [
    None,
    *((step, False) for step in STEPS if step != "refused file"),
    ("save", True),
    ("activate", True),
]


BLOCKED_BY_DELETION = ("deleted", "purge failed", "sent again and deleted")
SITUATIONS = ["unknown", "published", "blocked", *BLOCKED_BY_DELETION, "purged", "sent again"]


def prepare(library: Library, store: FailingStore, situation: str) -> None:
    for name, key in OTHERS.items():
        library.publish(submission(f"Texto do {name}.", document_id=name, doc_type="contrato"))
        if name == "bloqueado":
            library.publish(submission(None, document_id=name, doc_type=None))
        if name == "excluído":
            library.delete(key, NOW)
    if situation == "unknown":
        return
    if situation in ("purged", "sent again", "sent again and deleted"):
        # A vida anterior tinha outros leitores, uma restrição e o mesmo conteúdo.
        library.publish(submission(OLD, doc_type="ata"))
        library.publish(submission(None, doc_type="procedimento"))
        copy = store.backup()
        library.delete(KEY, NOW - timedelta(days=60))
        # Só o documento, sem remover o "excluído" dos outros.
        library.purge(NOW - timedelta(days=30))
        if situation != "purged":
            library.publish(submission(OLD, doc_type="contrato"))
        store.restore(replace(copy, records={KEY: copy.records[KEY]}))
    else:
        library.publish(submission(OLD, doc_type="contrato"))
    if situation == "blocked":
        library.publish(submission(None, doc_type=None))
    if situation in BLOCKED_BY_DELETION:
        library.delete(KEY, NOW - timedelta(days=30) if situation == "purge failed" else NOW)
    if situation == "purge failed":
        store.failing = "erase"
        library.purge(NOW)
        store.failing = None


@pytest.mark.parametrize("situation", SITUATIONS)
@pytest.mark.parametrize("failure", FAILURES, ids=str)
def test_no_combination_shows_more_than_before_or_after(
    situation: str, failure: tuple[str, bool] | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A mesma regra, lida uma vez por pergunta: são dezenas de milhares de leituras.
    monkeypatch.setattr(library_module, "can_read", ask_once)
    for doc_type, content in itertools.product(NEW_TYPES, CONTENTS.values()):
        store = FailingStore()
        library, _ = make(store)
        prepare(library, store, situation)
        others = {key: readers_of(library, key) for key in OTHERS.values()}
        assert [bool(readers) for readers in others.values()] == [True, False, False]
        before = readers_of(library, KEY)
        assert set(before) == (allowed("contrato") if situation in ("published", "sent again") else set())
        both = set(before) & allowed(doc_type)
        seen: list[dict[str, str]] = []
        with monkeypatch.context() as patch:
            if failure:
                STEPS[failure[0]][1](patch, library, store)
                patch.setattr(store, "after", failure[1])
            patch.setattr(store, "observe", watch(library, seen))
            result = library.publish(submission(content, doc_type=doc_type))
        after = readers_of(library, KEY)
        case = (doc_type, content, result.status, result.reason)

        entered = result.status in (Status.PUBLISHED, Status.UNCHANGED) or (
            # A resposta da troca se perdeu, mas ela aconteceu.
            result.reason == Reason.FAILED_ACTIVATION and failure == ("activate", True)
        )
        if entered:
            assert after == dict.fromkeys(allowed(doc_type), content), case
        elif result.reason == Reason.FAILED_ACCESS:
            # O armazenamento não aceitou nada: tudo fica como estava, e o relatório avisa.
            assert after == before, case
        else:
            assert after == dict.fromkeys(both, OLD), case
        if result.reason != Reason.FAILED_ACCESS:
            for during in seen[1:]:
                assert during in (dict.fromkeys(both, OLD), after), case
        if situation in BLOCKED_BY_DELETION:
            assert not after and not any(seen), case
            if failure is None:
                assert result.reason == Reason.DELETED, case
            library.undo_deletion(KEY)
            restored = (
                allowed("contrato")
                if failure and failure[0] == "access"
                else allowed("contrato") & allowed(doc_type)
            )
            assert set(readers_of(library, KEY)) == (restored if situation != "purge failed" else set()), case
        elif failure is None and doc_type == "contrato" and content in (OLD, "Texto novo."):
            assert entered, case
        if content == CONTENTS["of a deleted one"] or doc_type in (None, "boleto"):
            assert not entered, case
        assert {key: readers_of(library, key) for key in OTHERS.values()} == others, case
        record = store.record(KEY)
        assert record is None or store.version(KEY, record.version_id), case


class InterruptedStore(MemoryStore):
    """Roda uma ação de outra pessoa entre a gravação da versão nova e a troca."""

    def __init__(self) -> None:
        super().__init__()
        self.before_replace: Callable[[], object] | None = None

    def replace_record(self, record: Record, expected: Record | None) -> None:
        action, self.before_replace = self.before_replace, None
        if action:
            action()
        super().replace_record(record, expected)


def test_deleting_during_the_replacement_wins() -> None:
    store = InterruptedStore()
    library, _ = make(store)
    library.publish(submission())
    store.before_replace = lambda: library.delete(KEY, NOW)
    result = library.publish(submission("Segunda versão."))
    assert (result.status, result.reason) == (Status.BLOCKED, Reason.DELETED)
    assert text_of(library) is None
    library.undo_deletion(KEY)
    assert text_of(library) == "Primeira versão."


def test_purging_during_the_replacement_leaves_no_text_behind() -> None:
    store = InterruptedStore()
    library, _ = make(store)
    library.publish(submission())

    def delete_and_purge() -> None:
        library.delete(KEY, NOW)
        library.purge(NOW + timedelta(days=30))

    store.before_replace = delete_and_purge
    library.publish(submission("Segunda versão."))
    assert store.backup().records == {} and store.backup().versions == {}


def test_two_replacements_at_once_do_not_mix() -> None:
    store = InterruptedStore()
    library, _ = make(store)
    library.publish(submission())
    store.before_replace = lambda: library.publish(submission("Versão restrita.", doc_type="ata_restrita"))
    result = library.publish(submission("Segunda versão."))
    assert (result.status, result.reason) == (Status.REFUSED, Reason.CHANGED_MEANWHILE)
    assert text_of(library) == "Versão restrita."
    assert text_of(library, who=RESIDENT) is None


def test_the_same_replacement_sent_twice_at_once_stays_available() -> None:
    store = InterruptedStore()
    library, _ = make(store)
    store.before_replace = lambda: library.publish(submission())
    library.publish(submission())
    assert text_of(library) == "Primeira versão."


def test_a_deleted_document_disappears_at_once() -> None:
    library, _ = make()
    library.publish(submission())
    assert library.delete(KEY, NOW)
    assert text_of(library) is None
    assert library.documents_for(DIRECTOR, TODAY) == ()


def test_deleting_an_unknown_document_does_nothing() -> None:
    library, store = make()
    assert not library.delete(KEY, NOW)
    assert not library.undo_deletion(KEY)
    assert store.deletions() == ()


def test_a_deletion_can_be_undone_before_the_purge() -> None:
    library, _ = make()
    library.publish(submission())
    library.delete(KEY, NOW)
    assert library.purge(NOW + timedelta(days=30) - timedelta(microseconds=1)) == ()
    assert library.undo_deletion(KEY)
    assert text_of(library) == "Primeira versão."
    assert library.purge(NOW + timedelta(days=90)) == ()


def test_the_purge_erases_every_version_at_exactly_30_days() -> None:
    library, store = make()
    library.publish(submission())
    library.publish(submission("Segunda versão."))
    library.publish(submission("Outro documento.", document_id="outro"))
    library.delete(KEY, NOW)
    assert len(store.backup().versions[KEY]) == 2
    assert library.purge(NOW + timedelta(days=30)) == (KEY,)
    assert set(store.backup().versions) == set(store.backup().records) == {DocumentKey("aurora", "outro")}
    assert not library.undo_deletion(KEY)
    assert text_of(library) is None
    assert text_of(library, DocumentKey("aurora", "outro")) == "Outro documento."


def test_deleting_twice_keeps_the_first_date_and_undoing_restarts_it() -> None:
    library, _ = make()
    library.publish(submission())
    library.delete(KEY, NOW)
    library.delete(KEY, NOW + timedelta(days=20))
    library.undo_deletion(KEY)
    library.delete(KEY, NOW + timedelta(days=20))
    assert library.purge(NOW + timedelta(days=49)) == ()
    library.delete(KEY, NOW + timedelta(days=45))
    assert library.purge(NOW + timedelta(days=50)) == (KEY,)


def test_dates_without_a_time_zone_are_refused() -> None:
    library, _ = make()
    library.publish(submission())
    with pytest.raises(ValueError, match="time zone"):
        library.delete(KEY, datetime(2026, 12, 28))
    with pytest.raises(ValueError, match="time zone"):
        library.purge(datetime(2026, 12, 28))


@pytest.mark.parametrize("failing", [None, "erase", "finish_purge"])
def test_a_deleted_document_sent_again_stays_out_until_the_purge_ends(failing: str | None) -> None:
    store = FailingStore()
    library, _ = make(store)
    library.publish(submission())
    library.publish(submission("Segunda versão."))
    library.delete(KEY, NOW)
    if failing:
        store.failing = failing
        assert library.purge(NOW + timedelta(days=30)) == ()
        store.failing = None
    sent = [
        submission(),
        submission("Segunda versão."),
        submission("Terceira versão."),
        submission(document_id="outro"),
        submission("Segunda versão.", document_id="outro"),
        submission(doc_type="ata_restrita"),
    ]
    for each in sent:
        result = library.publish(each)
        reason = Reason.DELETED if each.document_id == "doc" else Reason.DELETED_CONTENT
        assert (result.status, result.reason) == (Status.BLOCKED, reason)
    assert library.documents_for(DIRECTOR, TODAY) == ()
    assert library.publish(submission(building="ipes")).status == Status.PUBLISHED
    assert library.undo_deletion(KEY) == (failing is None)
    if failing:
        assert library.purge(NOW + timedelta(days=30)) == (KEY,)
        assert library.publish(submission()).status == Status.PUBLISHED


@pytest.mark.parametrize("name", ["doc", "outro"])
@pytest.mark.parametrize("old_type", ["ata", "ata_restrita", None])
def test_a_document_sent_after_the_purge_inherits_nothing(name: str, old_type: str | None) -> None:
    library, store = make()
    key = DocumentKey("aurora", name)
    library.publish(submission("Versão antiga."))
    library.publish(submission(doc_type="contrato"))
    library.publish(submission(None, doc_type=old_type))
    copy = store.backup()
    library.delete(KEY, NOW)
    library.purge(NOW + timedelta(days=30))
    assert library.publish(submission(document_id=name, doc_type=None)).reason == Reason.NO_TYPE
    assert library.publish(submission(document_id=name, doc_type="procedimento")).status == Status.PUBLISHED
    expected = dict.fromkeys(allowed("procedimento"), "Primeira versão.")
    assert readers_of(library, key) == expected
    assert [len(versions) for versions in store.backup().versions.values()] == [1]
    before = state(store)
    store.restore(copy)
    assert state(store) == before
    assert readers_of(library, key) == expected


def test_restoring_an_old_copy_does_not_bring_a_deleted_document_back() -> None:
    library, store = make()
    library.publish(submission())
    copy = store.backup()
    library.delete(KEY, NOW)
    store.restore(copy)
    assert text_of(library) is None
    assert library.documents_for(DIRECTOR, TODAY) == ()
    library.reapply_deletions()
    assert text_of(library) is None
    assert library.undo_deletion(KEY)
    assert text_of(library) == "Primeira versão."


def test_restoring_an_old_copy_after_the_purge_brings_nothing_back() -> None:
    library, store = make()
    library.publish(submission())
    copy = store.backup()
    library.delete(KEY, NOW)
    library.purge(NOW + timedelta(days=30))
    store.restore(copy)
    assert text_of(library) is None
    assert not library.undo_deletion(KEY)
    assert store.backup().records == {} and store.backup().versions == {}


@pytest.mark.parametrize("contents", [("Igual.",) * 3, ("Um.", "Dois.", "Três.")])
def test_no_copy_restored_at_any_moment_changes_what_is_valid(contents: tuple[str, ...]) -> None:
    """Três envios da mesma identificação, com cada cópia possível voltando em cada momento seguinte."""
    steps: list[tuple[str, int]] = []
    for cycle in range(3):
        steps += [("publish", cycle), ("delete", cycle), ("start purge", cycle), ("purge", cycle)]
    types = ("ata", "contrato", "procedimento")

    def run(step: str, cycle: int, library: Library, store: FailingStore) -> None:
        at = NOW + timedelta(days=100 * cycle)
        if step == "publish":
            result = library.publish(submission(contents[cycle], doc_type=types[cycle]))
            assert result.status == Status.PUBLISHED
        elif step == "delete":
            assert library.delete(KEY, at)
            assert library.purge(at + timedelta(days=29)) == ()
        elif step == "start purge":
            store.failing = "erase"
            assert library.purge(at + timedelta(days=30)) == ()
            store.failing = None
        else:
            assert library.purge(at + timedelta(days=30)) == (KEY,)

    for copied, restored in itertools.combinations_with_replacement(range(len(steps)), 2):
        store = FailingStore()
        library, _ = make(store)
        copy = store.backup()
        for at, (step, cycle) in enumerate(steps):
            run(step, cycle, library, store)
            if at == copied:
                copy = store.backup()
            if at == restored:
                before = state(store)
                store.restore(copy)
                assert state(store) == before, (copied, restored)
            expected = dict.fromkeys(allowed(types[cycle]), contents[cycle]) if step == "publish" else {}
            assert readers_of(library, KEY) == expected, (copied, restored, at)


def test_a_copy_that_returns_during_the_purge_is_erased_before_a_new_submission() -> None:
    store = FailingStore()
    library, _ = make(store)
    library.publish(submission())
    copy = store.backup()
    library.delete(KEY, NOW)
    store.failing = "finish_purge"
    library.purge(NOW + timedelta(days=30))
    store.failing = None
    store.restore(copy)
    (deletion,) = store.deletions()
    assert not store.finish_purge(deletion)
    assert library.publish(submission()).reason == Reason.DELETED
    assert library.reapply_deletions() == (KEY,)
    assert store.backup().records == {} and store.backup().versions == {}
    assert library.publish(submission()).status == Status.PUBLISHED


def test_a_copy_made_in_the_middle_of_a_submission_does_not_remove_it() -> None:
    store = InterruptedStore()
    library, _ = make(store)
    library.publish(submission())
    library.delete(KEY, NOW)
    library.purge(NOW + timedelta(days=30))
    copies: list[Backup] = []
    store.before_replace = lambda: copies.append(store.backup())
    library.publish(submission())
    store.restore(copies[0])
    assert text_of(library) == "Primeira versão."


def test_a_copy_still_brings_back_the_content_of_a_valid_document() -> None:
    library, store = make()
    library.publish(submission())
    library.publish(submission(document_id="outro", content="Outro."))
    copy = store.backup()
    library.publish(submission("Segunda versão."))
    store.restore(copy)
    assert text_of(library) == "Primeira versão."
    lost = MemoryStore()
    lost.restore(copy)
    assert len(Library(lost, 2000, fake_read).documents_for(DIRECTOR, TODAY)) == 2


def test_a_copy_does_not_release_the_content_of_a_deleted_version() -> None:
    library, store = make()
    library.publish(submission())
    copy = store.backup()
    library.publish(submission("Segunda versão."))
    store.restore(copy)
    library.delete(KEY, NOW)
    result = library.publish(submission("Segunda versão.", document_id="outro"))
    assert result.reason == Reason.DELETED_CONTENT


def test_a_document_sent_again_can_be_deleted_and_undone() -> None:
    library, _ = make()
    library.publish(submission("Texto antigo."))
    library.delete(KEY, NOW)
    library.purge(NOW + timedelta(days=30))
    library.publish(submission())
    again = NOW + timedelta(days=40)
    library.delete(KEY, again)
    assert text_of(library) is None
    assert library.documents_for(DIRECTOR, TODAY) == ()
    assert library.publish(submission()).reason == Reason.DELETED
    assert library.purge(again + timedelta(days=30) - timedelta(microseconds=1)) == ()
    assert library.undo_deletion(KEY)
    assert text_of(library) == "Primeira versão."
    library.delete(KEY, again)
    assert library.purge(again + timedelta(days=30)) == (KEY,)


def test_a_late_purge_does_not_erase_a_document_sent_again() -> None:
    library, store = make()
    library.publish(submission())
    library.delete(KEY, NOW)
    (pending,) = store.deletions()
    store.start_purge(pending)
    (late,) = store.deletions()
    library.reapply_deletions()
    library.publish(submission())
    for deletion in (pending, late):
        store.erase(deletion)
        assert not store.start_purge(deletion)
        assert not store.finish_purge(deletion)
    assert text_of(library) == "Primeira versão."
    # A nova exclusão tem a mesma data e o mesmo conteúdo, mas é outra.
    library.delete(KEY, NOW)
    assert not store.start_purge(pending)


@pytest.mark.parametrize("moment", ["records", "is_current"])
def test_a_purge_that_ends_during_a_read_does_not_show_the_document(
    moment: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    for listing in (True, False):
        library, store = make()
        library.publish(submission())
        library.delete(KEY, NOW)
        method = moment if listing or moment == "is_current" else "version"
        real = getattr(store, method)

        def ends_meanwhile(*args: Any, store: MemoryStore = store, real: Any = real) -> Any:
            found = None if real == store.is_current else real(*args)
            Library(store, 2000, fake_read).purge(NOW + timedelta(days=30))
            return real(*args) if real == store.is_current else found

        monkeypatch.setattr(store, method, ends_meanwhile)
        if listing:
            assert library.documents_for(DIRECTOR, TODAY) == ()
        else:
            assert library.read(DIRECTOR, TODAY, KEY) is None
        assert store.deletions() == ()


@pytest.mark.parametrize("has_previous", [True, False])
@pytest.mark.parametrize("method", ["add_version", "replace_record"])
def test_a_submission_confirmed_before_the_purge_does_not_enter_after_it(
    method: str, has_previous: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, store = make()
    if has_previous:
        library.publish(submission())
    real = getattr(store, method)

    def after_a_whole_cycle(*args: Any) -> None:
        monkeypatch.undo()
        if method == "add_version" and not has_previous:
            library.publish(submission())
        assert library.delete(KEY, NOW)
        assert library.purge(NOW + timedelta(days=30)) == (KEY,)
        real(*args)

    monkeypatch.setattr(store, method, after_a_whole_cycle)
    result = library.publish(submission("Segunda versão."))
    assert (result.status, result.reason) == (Status.BLOCKED, Reason.DELETED)
    assert store.backup().records == {} and store.backup().versions == {}
    assert library.publish(submission("Segunda versão.")).status == Status.PUBLISHED


@pytest.mark.parametrize("after", [False, True])
@pytest.mark.parametrize("failing", ["erase", "finish_purge"])
def test_a_failed_purge_is_retried_and_cannot_be_undone(
    failing: str, after: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    store = FailingStore()
    library, _ = make(store)
    library.publish(submission())
    library.delete(KEY, NOW)
    store.failing, store.after = failing, after
    assert library.purge(NOW + timedelta(days=30)) == ()
    assert not library.undo_deletion(KEY)
    assert text_of(library) is None
    assert CONTENT_MARK not in str(capsys.readouterr())
    store.failing = None
    # Se só a resposta do fim se perdeu, a remoção já tinha terminado.
    ended = failing == "finish_purge" and after
    assert library.purge(NOW + timedelta(days=30)) == (() if ended else (KEY,))
    capsys.readouterr()
    assert library.purge(NOW + timedelta(days=31)) == ()
    assert capsys.readouterr().out == ""
    assert store.backup().versions == {}
    assert library.publish(submission()).status == Status.PUBLISHED


def test_a_purge_that_erased_only_a_part_keeps_the_block() -> None:
    class HalfErased(MemoryStore):
        half = True

        def erase(self, deletion: Deletion) -> None:
            if self.half:
                self._records.pop(deletion.key)
                raise OSError
            super().erase(deletion)

    store = HalfErased()
    library, _ = make(store)
    library.publish(submission())
    library.delete(KEY, NOW)
    assert library.purge(NOW + timedelta(days=30)) == ()
    assert library.publish(submission()).reason == Reason.DELETED
    assert library.publish(submission(document_id="outro")).reason == Reason.DELETED_CONTENT
    store.half = False
    assert library.purge(NOW + timedelta(days=30)) == (KEY,)
    assert library.publish(submission()).status == Status.PUBLISHED


def test_a_purge_that_could_not_start_can_still_be_undone() -> None:
    store = FailingStore()
    library, _ = make(store)
    library.publish(submission())
    library.delete(KEY, NOW)
    store.failing = "start_purge"
    assert library.purge(NOW + timedelta(days=30)) == ()
    store.failing = None
    assert library.publish(submission()).reason == Reason.DELETED
    assert library.undo_deletion(KEY)
    assert text_of(library) == "Primeira versão."


def test_a_purge_does_not_erase_a_deletion_undone_meanwhile() -> None:
    library, store = make()
    library.publish(submission())
    library.delete(KEY, NOW)
    (old,) = store.deletions()
    library.undo_deletion(KEY)
    assert not store.start_purge(old)
    library.delete(KEY, NOW + timedelta(days=1))
    assert not store.start_purge(old)
    assert isinstance(old, Deletion)


def test_reads_during_replacements_see_one_whole_version() -> None:
    library, _ = make()
    texts = [f"Versão {number}. " * 3 for number in range(30)]
    library.publish(submission(texts[0]))
    seen: set[str | None] = set()
    done = threading.Event()

    def read() -> None:
        while not done.is_set():
            seen.add(text_of(library))

    reader = threading.Thread(target=read)
    reader.start()
    for text in texts:
        library.publish(submission(text))
    done.set()
    reader.join()
    assert seen <= {text.strip() for text in texts}


def test_personal_data_is_masked_before_it_is_stored() -> None:
    library, store = make()
    content = "CPF 123.456.789-00, telefone (11) 98888-7777, e-mail ana.lima@example.com."
    result = library.publish(submission(content, title="Ata de ana.lima@example.com"))
    assert result.version and result.version.masked.total() == 4
    kept = repr(store.backup())
    assert all(piece not in kept for piece in ("123.456", "98888", "ana.lima"))
    assert "[CPF]" in kept and "[telefone]" in kept and "[e-mail]" in kept


def test_a_number_read_from_inside_personal_data_is_not_an_article() -> None:
    store = MemoryStore()
    for at, number in enumerate(("12345678900", "123456789-00", "123.456.789-00")):
        content = make_pdf(lines(f"Cláusula {number} fala da Ana."), lines("Art. 5 A piscina abre às 8h."))
        result = Library(store, 2000).publish(submission(document_id=f"doc-{at}", content=content))
        assert result.status == Status.PUBLISHED and result.version
        assert [chunk.article for chunk in result.version.chunks] == [None, "Art. 5"]
        assert all("123" not in str(b.article) for b in result.version.document.blocks)
    # Só os códigos de conteúdo ficam de fora, e eles não vêm do texto.
    assert "123456789" not in re.sub(r"[0-9a-f]{64}", "", repr(store.backup()))


def text_fields(value: Any, build: Callable[[Any], Any], path: str = "") -> Iterator[tuple[str, Any]]:
    """Cada texto guardado, com uma cópia de tudo em que só ele tem um CPF."""
    if type(value) is str:
        yield path, build("CPF 123.456.789-00")
    elif isinstance(value, tuple):
        items = cast("tuple[Any, ...]", value)
        if items:
            yield from text_fields(items[0], lambda new: build((new, *items[1:])), path)
    elif is_dataclass(value) and not isinstance(value, type):
        for f in fields(value):

            def rebuild(new: Any, name: str = f.name) -> Any:
                return build(replace(cast(Any, value), **{name: new}))

            yield from text_fields(getattr(value, f.name), rebuild, f"{path}.{f.name}".strip("."))


def test_every_stored_text_goes_through_the_mask_and_the_final_check() -> None:
    block = Block("table", "a", 1, 0, "Art. 1", rows=(("a",),), row_pages=(1,), source_text="a")
    part = Part("a", 1, " ")
    chunk = Chunk(
        "id",
        "doc",
        "aurora",
        "ata",
        "Ata",
        ("a",),
        "Art. 1",
        (1,),
        0,
        (part,),
        "a",
        "a",
        table_sources=("a",),
    )
    version = Version("id", "hash", Document("hash", (Page(1, "a"),), (block,), ()), (chunk,), Counter())
    changed = dict(text_fields(version, lambda new: new))
    declared = {
        f"{path}{f.name}"
        for kind, path in (
            (Version, ""),
            (Document, "document."),
            (Page, "document.pages."),
            (Block, "document.blocks."),
            (Chunk, "chunks."),
            (Part, "chunks.parts."),
        )
        for f in fields(kind)
        if "str" in str(f.type) and "Counter" not in str(f.type)
    }
    assert declared <= set(changed)
    assert mask_fields(version) == version
    for path, leaking in changed.items():
        assert mask_fields(leaking) != leaking, path
        assert "123.456" not in repr(mask_fields(leaking)), path


def test_an_unknown_kind_of_field_is_refused_instead_of_ignored() -> None:
    with pytest.raises(TypeError):
        mask_fields(cast(Any, ["CPF 123.456.789-00"]))


@pytest.mark.parametrize("block", ORDINARY, ids=range(len(ORDINARY)))
def test_ordinary_numbers_are_published_unchanged(block: Block) -> None:
    document = Document("hash", (Page(1, ""),), (block,), ())
    library = Library(MemoryStore(), 2000, lambda _: document)
    result = library.publish(submission())
    assert result.status == Status.PUBLISHED and result.version
    assert result.version.masked.total() == 0
    assert result.version.document.blocks[0].rows == block.rows
    assert result.version.document.blocks[0].text == block.text


def test_a_table_of_ranges_is_published_unchanged() -> None:
    rows = [["Faixa de consumo", "Qtd"], ["2000-3000", "12"], ["3001-4000", "15"]]
    library = Library(MemoryStore(), 2000)
    result = library.publish(submission(content=make_pdf(table(rows, [150, 90]))))
    assert result.status == Status.PUBLISHED and result.version
    assert result.version.document.blocks[0].rows == tuple(map(tuple, rows))


def test_personal_data_that_appears_in_a_chunk_is_masked(monkeypatch: pytest.MonkeyPatch) -> None:
    library, store = make()
    real = library_module.split_document

    def unmasked(document: Document, *rest: Any) -> Any:
        split = real(document, *rest)
        return replace(split, chunks=tuple(replace(c, search_text="(11) 98888-7777") for c in split.chunks))

    monkeypatch.setattr(library_module, "split_document", unmasked)
    assert library.publish(submission()).status == Status.PUBLISHED
    assert "98888" not in repr(store.backup())


def test_an_amount_cut_from_its_currency_does_not_refuse_the_document() -> None:
    store = MemoryStore()
    result = Library(store, 20, fake_read).publish(submission("Cobertura total de R$ 120.000.000-10"))
    assert result.status == Status.PUBLISHED


def test_a_document_with_personal_data_left_is_not_published(monkeypatch: pytest.MonkeyPatch) -> None:
    library, store = make()

    def unstable(value: Any) -> Any:
        return replace(value, id="outro") if isinstance(value, Version) else value

    monkeypatch.setattr(library_module, "mask_fields", unstable)
    result = library.publish(submission())
    assert (result.status, result.reason) == (Status.REFUSED, Reason.PERSONAL_DATA_LEFT)
    assert store.backup().versions == {}


def test_a_new_rule_processes_the_same_content_again() -> None:
    library, store = make()
    first = library.publish(submission())
    again: Result = Library(store, 500, fake_read).publish(submission())
    assert again.status == Status.PUBLISHED
    assert first.version and again.version and first.version.id != again.version.id


def test_logs_follow_the_contract_and_show_no_content(capsys: pytest.CaptureFixture[str]) -> None:
    library, _ = make()
    library.publish(submission(f"{CONTENT_MARK} um", title=CONTENT_MARK, document_id=CONTENT_MARK))
    library.publish(
        submission(
            f"{CONTENT_MARK} dois", title=CONTENT_MARK, document_id=CONTENT_MARK, doc_type=CONTENT_MARK
        )
    )
    output = capsys.readouterr()
    events = [json.loads(line) for line in io.StringIO(output.out)]
    assert [(e["stage"], e["result"], e.get("error_code")) for e in events] == [
        ("publish", "ok", None),
        ("publish", "error", "TIPO_SEM_LEITOR"),
    ]
    assert CONTENT_MARK not in output.out + output.err


@pytest.mark.parametrize("reason", list(Reason))
def test_every_reason_is_accepted_by_the_log_contract(reason: Reason) -> None:
    event = {"trace_id": "0" * 8 + "-0000-0000-0000-" + "0" * 12, "stage": "publish", "result": "error"}
    assert Contract("logging/event.schema.json").accepts({**event, "error_code": reason.value})
