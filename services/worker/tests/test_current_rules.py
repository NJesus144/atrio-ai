from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from shared_reading import read_once
from test_ingestion import lines, make_pdf
from test_library import person
from test_local import BUILDINGS, LOCAL, add_building, entry
from test_search import DIRECTOR, RESIDENT, library_with, publish

from atrio_worker.ingestion import Block, Document, Page
from atrio_worker.ingestion import library as library_module
from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.ingestion.library import Library, Result
from atrio_worker.ingestion.store import DocumentKey, MemoryStore
from atrio_worker.local import load_rules, lost_marks, main, process_folder
from atrio_worker.retrieval.material import CurrentRules, Notice, NoticeKind, Passage
from atrio_worker.retrieval.rules import Change, ChangeKind, DoubtfulRule, InvalidRule, Mark, Rules
from atrio_worker.retrieval.search import Search
from atrio_worker.retrieval.words import WordRanker

TODAY = date(2026, 12, 28)
START = date(2026, 10, 1)
END = date(2027, 3, 31)
OLD_TEXT = "A piscina abre das 8h às 22h. Crianças entram acompanhadas."
NEW_TEXT = "A assembleia decidiu: a piscina abre das 9h às 20h."

type Corpus = tuple[Library, Rules, list[Result]]


@pytest.fixture(scope="session")
def corpus() -> Corpus:
    library = Library(MemoryStore(), 2000, read_once)
    return library, load_rules(BUILDINGS), process_folder(BUILDINGS, library)


def mark(name: str, text: str) -> Mark:
    return Mark(DocumentKey(name.split("-")[0], name), text)


def change(kind: ChangeKind = ChangeKind.REPLACES, **changes: Any) -> Change:
    end = END if kind == ChangeKind.SUSPENDS else None
    altered = None if kind == ChangeKind.INCLUDES else mark("aurora-regimento", "das 8h às 22h")
    by = mark("aurora-ata", "das 9h às 20h")
    return replace(Change("um", kind, altered, by, START, end), **changes)


def pool(by_type: str = "ata", by_text: str = NEW_TEXT) -> Library:
    return library_with(
        ("aurora", "aurora-regimento", "regimento", OLD_TEXT), ("aurora", "aurora-ata", by_type, by_text)
    )


def chunks_with(library: Library, wanted: Mark) -> list[Chunk]:
    document = library.read(DIRECTOR, TODAY, wanted.key)
    assert document
    return [chunk for chunk in document.version.chunks if wanted.spans(chunk.text)]


def material(
    library: Library, rules: Rules, *wanted: Mark, who: dict[str, Any] = RESIDENT, today: date = TODAY
) -> tuple[Passage, ...]:
    chunks = [chunk for item in wanted for chunk in chunks_with(library, item)]
    assert len(chunks) == len(wanted)
    return CurrentRules(library, rules).build(who, today, chunks)


def without_neighbors(passages: tuple[Passage, ...]) -> tuple[Passage, ...]:
    """O primeiro trecho e os que trazem a mudança ou a dúvida."""
    return (passages[0], *(passage for passage in passages if passage.attached))


def regulation(library: Library, *changes: Change, **options: Any) -> tuple[Passage, ...]:
    return material(library, Rules(changes), mark("aurora-regimento", "A piscina"), **options)


def kinds(passage: Passage) -> list[NoticeKind]:
    return [notice.kind for notice in passage.notices]


def everything(passages: tuple[Passage, ...]) -> str:
    return " ".join(repr(passages).replace("\\n", " ").split())


def by_id(rules: Rules, name: str) -> Change:
    return next(item for item in rules.changes if item.id == name)


def altered(item: Change) -> Mark:
    assert item.altered
    return item.altered


def test_every_confirmed_change_is_linked_to_the_documents(corpus: Corpus) -> None:
    _, rules, results = corpus
    assert (len(rules.changes), len(rules.doubtful)) == (31, 1)
    assert sum(item.altered is None for item in rules.changes) == 6
    assert lost_marks(rules, results) == []


def test_no_old_text_of_the_corpus_reaches_the_material(corpus: Corpus) -> None:
    library, rules, _ = corpus
    for item in rules.changes:
        if item.altered is None:
            continue
        [chunk] = chunks_with(library, item.altered)
        passages = material(library, rules, item.altered, who=DIRECTOR)
        shown = everything(passages)
        if item.id == "porto-alt-5":
            # A suspensão cita o horário suspenso dentro do próprio texto marcado.
            shown = shown.replace(item.by.text, "")
        assert item.altered.text not in shown, item.id
        # Sozinha, para outra mudança no mesmo trecho não atrapalhar: o que não foi marcado continua.
        alone = material(library, Rules((replace(item, replaces=None),)), item.altered, who=DIRECTOR)[0]
        [(start, end)] = item.altered.spans(chunk.text)
        found = passages[0]
        assert (found.id, found.pages, found.attached) == (chunk.id, chunk.pages, False)
        assert alone.text.startswith(chunk.text[:start]) and alone.text.endswith(chunk.text[end:]), item.id
        current = rules.current(item, TODAY)
        assert current
        [source] = [p for p in passages[1:] if p.key == current.by.key and current.by.spans(p.text)]
        assert source.attached and source.pages
        assert source.id in [notice.source for notice in found.notices]


def test_the_last_change_of_a_sequence_is_the_current_one(corpus: Corpus) -> None:
    library, rules, _ = corpus
    first, second = by_id(rules, "ipes-alt-1"), by_id(rules, "ipes-alt-2")
    who = person("morador", "ipes")
    passages = without_neighbors(material(library, rules, altered(first), who=who))
    assert [p.key.document_id for p in passages] == ["ipes-regimento", "ipes-ata-2026-08-18"]
    assert "das 5h às 22h" in passages[1].text
    both = material(library, rules, altered(first), altered(second), who=who)
    assert "das 6h às 22h" not in everything(both) and "das 5h às 23h" not in everything(both)
    # Antes da segunda mudança, vale a primeira, com a data em que ela muda.
    before = without_neighbors(material(library, rules, altered(first), who=who, today=date(2026, 8, 31)))
    assert before[1].key.document_id == "ipes-ata-2025-05-13"
    assert "das 5h às 23h" in before[1].text
    assert Notice(NoticeKind.WILL_CHANGE, "das 5h às 23h", date(2026, 9, 1)) in before[1].notices


def test_a_suspension_of_the_corpus_shows_its_dates_and_ends(corpus: Corpus) -> None:
    library, rules, _ = corpus
    item = by_id(rules, "mirante-alt-3")
    who = person("morador", "mirante")
    inside = without_neighbors(material(library, rules, altered(item), who=who, today=date(2027, 2, 28)))
    assert len(inside) == 2
    assert "[regra suspensa de 01/08/2026 a 28/02/2027]" in inside[0].text
    assert item.by.spans(inside[1].text)
    for passage in inside:
        assert ("SUSPENSA", item.start, item.end) in [(n.kind, n.start, n.end) for n in passage.notices]
    [after] = without_neighbors(material(library, rules, altered(item), who=who, today=date(2027, 3, 1)))
    assert altered(item).spans(after.text) and not after.notices


@pytest.mark.parametrize("name", ["aurora-alt-4", "mirante-alt-5"])
def test_a_restricted_change_of_the_corpus_reveals_nothing(corpus: Corpus, name: str) -> None:
    library, rules, _ = corpus
    item = by_id(rules, name)
    passages = material(library, rules, altered(item), who=person("morador", item.by.key.building))
    assert altered(item).text not in everything(passages)
    assert item.by.key.document_id not in everything(passages)
    assert Notice(NoticeKind.UNCONFIRMED) in passages[0].notices
    assert "[esta regra não pode ser confirmada]" in passages[0].text


def test_the_late_payment_fine_always_has_the_doubt(corpus: Corpus) -> None:
    library, rules, _ = corpus
    [rule] = rules.doubtful
    for profile in ("morador", "diretoria"):
        found, origin = without_neighbors(material(library, rules, rule.mark, who=person(profile, "mirante")))
        assert rule.mark.spans(found.text)
        assert Notice(NoticeKind.DOUBTFUL, "multa de 20% sobre o débito", source=origin.id) in found.notices
        assert origin.key.document_id == "mirante-ata-2026-03-24"


def test_a_replaced_text_leaves_and_the_current_rule_comes_along() -> None:
    library = pool()
    old, new = regulation(library, change())
    assert old.text == "A piscina abre [texto alterado por outra regra]. Crianças entram acompanhadas."
    assert old.notices == (Notice(NoticeKind.REPLACED, start=START, source=new.id),)
    assert (new.text, new.pages, new.attached, new.notices) == (NEW_TEXT, (1,), True, ())
    # Se a busca já trouxe a regra atual, ela não se repete.
    both = material(
        library, Rules((change(),)), mark("aurora-ata", "piscina"), mark("aurora-regimento", "piscina")
    )
    assert both == (replace(new, attached=False), old)


def test_a_revoked_text_brings_what_revoked_it() -> None:
    old, new = regulation(pool(), change(ChangeKind.REVOKES))
    assert "[texto revogado]" in old.text and kinds(old) == [NoticeKind.REVOKED]
    assert new.key.document_id == "aurora-ata"


def check_a_restricted_change_looks_like_a_missing_one() -> None:
    restricted = regulation(pool("ata_restrita"), change())
    alone = library_with(("aurora", "aurora-regimento", "regimento", OLD_TEXT))
    assert restricted == regulation(alone, change())
    assert [p.notices for p in restricted] == [(Notice(NoticeKind.UNCONFIRMED),)]
    assert "das 8h às 22h" not in everything(restricted)


def test_a_restricted_change_looks_like_a_missing_one() -> None:
    check_a_restricted_change_looks_like_a_missing_one()
    assert len(regulation(pool("ata_restrita"), change(), who=DIRECTOR)) == 2


def test_the_restricted_test_fails_without_the_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    def allow(_: object) -> bool:
        return True

    monkeypatch.setattr(library_module, "can_read", allow)
    with pytest.raises(AssertionError):
        check_a_restricted_change_looks_like_a_missing_one()


def test_a_found_chunk_is_checked_again() -> None:
    library = pool()
    [chunk] = chunks_with(library, mark("aurora-regimento", "piscina"))
    build = CurrentRules(library, Rules()).build
    assert len(build(RESIDENT, TODAY, [chunk, chunk])) == 1
    assert build(person("morador", "ipes"), TODAY, [chunk]) == ()
    publish(library, "aurora", "aurora-regimento", "regimento", "A piscina fechou.")
    assert build(RESIDENT, TODAY, [chunk]) == ()


def test_a_future_change_keeps_the_rule_and_tells_the_date() -> None:
    day_before = date(2026, 9, 30)
    for kind, end in ((ChangeKind.REPLACES, None), (ChangeKind.SUSPENDS, END)):
        [old] = regulation(pool(), change(kind), today=day_before)
        assert old.text == OLD_TEXT
        assert old.notices == (Notice(NoticeKind.WILL_CHANGE, "das 8h às 22h", START, end),)
    [hidden] = regulation(pool("ata_restrita"), change(), today=day_before)
    assert hidden.text == OLD_TEXT and not hidden.notices
    [new] = material(pool(), Rules((change(),)), mark("aurora-ata", "piscina"), today=day_before)
    assert new.notices == (Notice(NoticeKind.NOT_STARTED, "das 9h às 20h", START),)
    included = change(ChangeKind.INCLUDES)
    [new] = material(pool(), Rules((included,)), mark("aurora-ata", "piscina"), today=day_before)
    assert kinds(new) == [NoticeKind.NOT_STARTED]
    [new] = material(pool(), Rules((included,)), mark("aurora-ata", "piscina"))
    assert new.text == NEW_TEXT and not new.notices


def test_a_finished_suspension_does_not_look_current() -> None:
    text = "Fica suspenso o uso da piscina para obras."
    item = change(ChangeKind.SUSPENDS, by=mark("aurora-ata", "Fica suspenso o uso da piscina"))
    wanted = mark("aurora-ata", "obras")
    [inside] = material(pool(by_text=text), Rules((item,)), wanted, today=END)
    assert inside.text == text
    assert inside.notices == (Notice(NoticeKind.SUSPENDED, item.by.text, START, END),)
    [after] = material(pool(by_text=text), Rules((item,)), wanted, today=date(2027, 4, 1))
    assert after.text == "[suspensão encerrada em 31/03/2027] para obras."
    assert kinds(after) == [NoticeKind.SUSPENSION_ENDED]


def sequence(last_type: str = "ata") -> tuple[Library, Change, Change]:
    library = pool()
    publish(library, "aurora", "aurora-ata-2", last_type, "Agora a piscina abre das 10h às 18h.")
    later = date(2026, 11, 1)
    # O prazo da primeira acabou: o texto original não volta.
    first = change(end=date(2026, 10, 31))
    second = change(id="dois", by=mark("aurora-ata-2", "das 10h às 18h"), start=later)
    return library, first, second


@pytest.mark.parametrize("linked", [False, True])
def test_the_middle_of_a_sequence_is_not_shown_as_current(linked: bool) -> None:
    library, first, second = sequence()
    if linked:
        second = replace(second, altered=first.by, replaces="um")
    old, last = regulation(library, first, second)
    assert last.key.document_id == "aurora-ata-2"
    assert "das 8h às 22h" not in everything((old, last))
    middle, last = material(library, Rules((first, second)), first.by)
    assert "das 9h às 20h" not in everything((middle, last))
    assert last.key.document_id == "aurora-ata-2"


def test_a_sequence_that_ends_in_a_restricted_change_cannot_be_confirmed() -> None:
    library, first, second = sequence("ata_restrita")
    [old] = regulation(library, first, replace(second, altered=first.by, replaces="um"))
    assert set(old.notices) == {Notice(NoticeKind.UNCONFIRMED)}


SUSPENSION_TEXT = "Fica suspenso o uso da piscina até 31 de março, para obras."
ENDED_ON = date(2026, 12, 1)
SHORT_END = date(2026, 12, 20)
SUSPENSION = change(ChangeKind.SUSPENDS, by=mark("aurora-ata", "Fica suspenso o uso da piscina"))
REVOCATION = change(
    ChangeKind.REVOKES, id="dois", altered=SUSPENSION.by, by=mark("aurora-ata-2", "acabou"), start=ENDED_ON
)
SHORTER = replace(REVOCATION, kind=ChangeKind.SUSPENDS, end=SHORT_END, replaces="um")
ENDINGS = {
    "revoked": REVOCATION,
    "revoked and linked": replace(REVOCATION, replaces="um"),
    "other words revoked": replace(
        REVOCATION, replaces="um", altered=mark("aurora-ata", "piscina até 31 de março")
    ),
    "shorter": SHORTER,
    "shorter by the deadline": replace(SHORTER, altered=mark("aurora-ata", "até 31 de março")),
    "shorter over the rule": replace(SHORTER, altered=SUSPENSION.altered),
}


def suspended_pool(last_type: str = "ata") -> Library:
    library = pool(by_text=SUSPENSION_TEXT)
    publish(library, "aurora", "aurora-ata-2", last_type, "A obra acabou.")
    return library


def both_sides(
    library: Library, ending: Change, today: date, who: dict[str, Any] = RESIDENT
) -> tuple[Passage, Passage]:
    wanted = mark("aurora-regimento", "piscina"), mark("aurora-ata", "obras")
    rule, source, *_ = material(library, Rules((SUSPENSION, ending)), *wanted, who=who, today=today)
    return rule, source


@pytest.mark.parametrize("name", ENDINGS)
def test_a_suspension_ended_by_another_change_does_not_come_back(name: str) -> None:
    library, ending = suspended_pool(), ENDINGS[name]
    shorter = ending.kind == ChangeKind.SUSPENDS
    rule, source = both_sides(library, ending, date(2026, 11, 30))
    assert [(n.kind, n.end) for n in rule.notices] == [(NoticeKind.SUSPENDED, END)] or name.endswith("rule")
    assert Notice(NoticeKind.SUSPENDED, SUSPENSION.by.text, START, END) in source.notices

    rule, source = both_sides(library, ending, ENDED_ON)
    if shorter:
        assert {(n.kind, n.start, n.end) for n in rule.notices} == {("SUSPENSA", ENDED_ON, SHORT_END)}
        assert END not in [n.end for n in source.notices]
    for today in (TODAY, END, date(2027, 5, 1)) if shorter else (ENDED_ON, TODAY, END, date(2027, 5, 1)):
        rule, source = both_sides(library, ending, today)
        assert (rule.text, rule.notices) == (OLD_TEXT, ())
        assert SUSPENSION.by.text not in everything((source,))
        assert not ending.altered or ending.altered.text not in source.text
        assert NoticeKind.SUSPENDED not in kinds(source)
        last_day = SHORT_END if shorter else date(2026, 11, 30)
        assert Notice(NoticeKind.SUSPENSION_ENDED, start=START, end=last_day) in source.notices


@pytest.mark.parametrize("name", ENDINGS)
def test_a_restricted_end_of_a_suspension_reveals_nothing(name: str) -> None:
    ending = ENDINGS[name]
    library = suspended_pool("ata_restrita")
    for today in (ENDED_ON, TODAY, END):
        sides = both_sides(library, ending, today)
        assert sides == both_sides(pool(by_text=SUSPENSION_TEXT), ending, today)
        for passage in sides:
            assert set(passage.notices) == {Notice(NoticeKind.UNCONFIRMED)}
        assert "das 8h às 22h" not in sides[0].text and SUSPENSION.by.text not in sides[1].text
    # Depois do prazo que a pessoa conhece, a regra volta, sem a data do documento restrito.
    rule, source = both_sides(library, ending, date(2027, 4, 1))
    assert (rule.text, rule.notices) == (OLD_TEXT, ())
    assert Notice(NoticeKind.SUSPENSION_ENDED, start=START, end=END) in source.notices
    for day in (ENDED_ON, date(2026, 11, 30), SHORT_END):
        assert repr(day) not in repr((rule, source))
    assert both_sides(library, ending, TODAY, who=DIRECTOR)[0].text == OLD_TEXT


def test_a_rule_replaced_during_its_suspension_shows_only_the_new_one() -> None:
    new = replace(REVOCATION, kind=ChangeKind.REPLACES, replaces="um", altered=SUSPENSION.altered)
    rule, source = both_sides(suspended_pool(), new, TODAY)
    assert kinds(rule) == [NoticeKind.REPLACED]
    assert kinds(source) == [NoticeKind.REPLACED]


@pytest.mark.parametrize(
    "others",
    [
        # Suspende ou substitui o texto da suspensão, sem dizer se ela acabou.
        [replace(SHORTER, replaces=None)],
        [replace(REVOCATION, kind=ChangeKind.REPLACES)],
        [replace(REVOCATION, kind=ChangeKind.REPLACES, replaces="um")],
        # Revoga só uma parte, ou outro texto da mesma ata.
        [replace(REVOCATION, altered=mark("aurora-ata", "o uso da piscina"))],
        [replace(REVOCATION, altered=mark("aurora-ata", "até 31 de março"))],
        # Revoga a regra ou a suspensão dela?
        [replace(REVOCATION, replaces="um", altered=SUSPENSION.altered)],
        [replace(REVOCATION, kind=ChangeKind.INCLUDES, replaces="um", altered=None)],
        # Revogada antes de começar.
        [replace(REVOCATION, start=START)],
        # Duas suspensões da mesma regra ao mesmo tempo, sem ligação.
        [replace(SHORTER, replaces=None, altered=SUSPENSION.altered)],
        [REVOCATION, replace(SHORTER, id="tres")],
    ],
)
def test_an_unclear_end_of_a_suspension_is_refused(others: list[Change]) -> None:
    with pytest.raises(InvalidRule) as refused:
        Rules((SUSPENSION, *others))
    assert sum(item.id in str(refused.value) for item in (SUSPENSION, *others)) == 2


def test_what_does_not_touch_a_suspension_is_accepted() -> None:
    again = replace(SHORTER, id="tres", replaces=None, altered=SUSPENSION.altered, start=TODAY, end=END)
    # Encerrada a primeira, outra suspensão pode começar.
    Rules((SUSPENSION, REVOCATION, again))
    extended = replace(SHORTER, altered=SUSPENSION.altered)
    Rules((SUSPENSION, extended, replace(extended, id="tres", replaces="dois", start=SHORT_END)))
    included = Change("outra", ChangeKind.INCLUDES, None, mark("aurora-ata", "para obras"), START)
    Rules((SUSPENSION, included, replace(REVOCATION, altered=included.by)))


NEW_TEXTS = {"um": "das 9h às 20h", "dois": "das 10h às 18h"}
SECOND = mark("aurora-ata-2", NEW_TEXTS["dois"])
ORDERS = {
    "before": date(2026, 9, 1),
    "same day": START,
    "after": date(2026, 11, 1),
    "later": date(2027, 5, 1),
}
SECOND_TARGETS = {
    "rule": mark("aurora-regimento", "das 8h às 22h"),
    "longer rule": mark("aurora-regimento", "abre das 8h às 22h"),
    "new text": mark("aurora-ata", "das 9h às 20h"),
    "longer new text": mark("aurora-ata", "abre das 9h às 20h"),
    "shorter new text": mark("aurora-ata", "às 20h"),
    "rest of the source": mark("aurora-ata", "assembleia decidiu"),
}
# O começo de cada situação: antes de tudo, cada início e o dia depois de cada fim.
DAYS = [
    date(2026, 9, 1),
    START,
    date(2026, 11, 1),
    date(2026, 12, 16),
    date(2027, 4, 1),
    date(2027, 5, 1),
    date(2027, 6, 16),
]
# Revogar ou suspender uma revogação, ou trocar o texto de uma suspensão, não diz o que volta a valer.
UNCLEAR = [
    (ChangeKind.REVOKES, ChangeKind.REVOKES),
    (ChangeKind.REVOKES, ChangeKind.SUSPENDS),
    (ChangeKind.SUSPENDS, ChangeKind.REPLACES),
]


def pairs(first_kind: ChangeKind, second_kind: ChangeKind) -> list[tuple[str, Change, Change]]:
    """Todas as formas de a segunda mudança mexer na regra ou no texto da primeira."""
    first = change(first_kind)
    targets = {"nothing": None} if second_kind == ChangeKind.INCLUDES else SECOND_TARGETS
    found: list[tuple[str, Change, Change]] = []
    for target, altered_text in targets.items():
        for order, start in ORDERS.items():
            for link in (None, "um"):
                end = None
                if second_kind == ChangeKind.SUSPENDS:
                    end = date(2026, 12, 15) if start.year == 2026 else date(2027, 6, 15)
                second = Change("dois", second_kind, altered_text, SECOND, start, end, link)
                found.append((f"{target}, {order}{', linked' if link else ''}", first, second))
    return found


def texts_in_force(first: Change, second: Change, today: date) -> dict[str, bool]:
    """Conta à parte do código: diz se a regra original, o texto da 1ª e o da 2ª valem no dia."""
    regulation_key = mark("aurora-regimento", "").key
    both = (first, second)
    over_rule = {item.id: item.altered is not None and item.altered.key == regulation_key for item in both}
    suspends = {item.id: item.kind == ChangeKind.SUSPENDS for item in both}
    running = {
        item.id: item.start <= today and not (suspends[item.id] and item.end and today > item.end)
        for item in both
    }
    about_new_text = second.altered in [SECOND_TARGETS[name] for name in SECOND_TARGETS if "new" in name]
    rule = not any(over_rule[item.id] and running[item.id] for item in both)
    if not (second.replaces or about_new_text or (over_rule["um"] and over_rule["dois"])):
        return {"rule": rule, **running}
    one, two = sorted(both, key=lambda item: item.start)
    # A suspensão da regra permite que ela volte; qualquer outra mudança a encerra.
    stopped = running[two.id] if suspends[two.id] and not suspends[one.id] else two.start <= today
    if suspends[one.id] and stopped:
        rule = not running[two.id] if suspends[two.id] or over_rule[two.id] else True
    return {"rule": rule, one.id: running[one.id] and not stopped, two.id: running[two.id]}


@pytest.fixture(scope="module")
def three_sources() -> dict[str, Library]:
    def build(last_type: str | None) -> Library:
        library = pool()
        if last_type:
            publish(library, "aurora", "aurora-ata-2", last_type, "Agora a piscina abre das 10h às 18h.")
        return library

    return {"public": build("ata"), "restricted": build("ata_restrita"), "missing": build(None)}


@pytest.mark.parametrize("first_kind", ChangeKind)
@pytest.mark.parametrize("second_kind", ChangeKind)
def test_no_pair_of_changes_shows_a_text_out_of_force(
    three_sources: dict[str, Library], first_kind: ChangeKind, second_kind: ChangeKind
) -> None:
    accepted: list[str] = []
    for name, first, second in pairs(first_kind, second_kind):
        try:
            rules = Rules((first, second))
        except InvalidRule as refused:
            assert "dois" in str(refused) and "um" in str(refused)
            continue
        accepted.append(name)
        for today in DAYS:
            in_force = texts_in_force(first, second, today)
            for start in ("aurora-regimento", "aurora-ata", "aurora-ata-2"):
                wanted, where = mark(start, "piscina"), (name, str(today), start)
                shown = material(three_sources["public"], rules, wanted, today=today)
                check_texts(shown, in_force, True, where)
                if start != "aurora-ata-2":
                    shown = material(three_sources["restricted"], rules, wanted, today=today)
                    check_texts(shown, in_force, False, where)
                    assert shown == material(three_sources["missing"], rules, wanted, today=today), where
    if second_kind != ChangeKind.INCLUDES:
        independent = first_kind == ChangeKind.INCLUDES
        assert ("new text, after, linked" in accepted) == ((first_kind, second_kind) not in UNCLEAR)
        for name in ("rule, same day", "longer rule, after"):
            assert (name in accepted) == independent


def check_texts(
    passages: tuple[Passage, ...], in_force: dict[str, bool], all_public: bool, where: object
) -> None:
    texts = {"aurora-regimento": ("rule", "das 8h às 22h")}
    texts |= {f"aurora-ata{suffix}": (name, NEW_TEXTS[name]) for name, suffix in (("um", ""), ("dois", "-2"))}
    for passage in passages:
        name, text = texts[passage.key.document_id]
        if in_force[name]:
            # Com tudo à vista, o que vale também não pode sumir.
            assert text in passage.text or not all_public, (where, passage)
        elif text in passage.text:
            assert NoticeKind.NOT_STARTED in kinds(passage), (where, passage)
        else:
            assert passage.notices, (where, passage)


REPLACED = change()
SUSPENDED_LATER = change(
    ChangeKind.SUSPENDS, id="dois", by=SECOND, start=date(2026, 11, 1), end=END, replaces="um"
)


@pytest.mark.parametrize(
    "second",
    [
        replace(SUSPENDED_LATER, replaces=None),
        replace(SUSPENDED_LATER, replaces=None, altered=SECOND_TARGETS["longer rule"]),
        replace(REPLACED, id="dois", altered=SECOND_TARGETS["longer rule"], start=date(2026, 11, 1)),
        change(ChangeKind.REVOKES, id="dois", altered=SECOND_TARGETS["longer rule"], start=TODAY),
        replace(REPLACED, id="dois", by=SECOND),
    ],
)
def test_two_changes_of_the_same_text_without_a_link_are_refused(second: Change) -> None:
    for both in ((REPLACED, second), (second, REPLACED)):
        with pytest.raises(InvalidRule, match=r"um e dois|dois e um"):
            Rules(both)


def test_two_changes_that_follow_the_same_one_at_the_same_time_are_refused() -> None:
    third = change(id="tres", by=mark("aurora-ata-3", "das 7h às 9h"), start=TODAY, replaces="um")
    with pytest.raises(InvalidRule, match=r"dois e tres|tres e dois"):
        Rules((REPLACED, SUSPENDED_LATER, third))
    Rules((REPLACED, SUSPENDED_LATER, replace(third, start=date(2027, 4, 1))))


def test_a_renewed_suspension_still_competes_over_the_same_rule() -> None:
    renewed = replace(
        SHORTER, id="tres", altered=SUSPENSION.by, by=mark("aurora-ata-3", "até junho"), end=date(2027, 6, 30)
    )
    unlinked = replace(REPLACED, id="dois", by=SECOND, start=date(2027, 4, 1))
    for both in ((SUSPENSION, renewed, unlinked), (unlinked, renewed, SUSPENSION)):
        with pytest.raises(InvalidRule, match=r"dois e tres|tres e dois"):
            Rules(both)
    # A suspensão sem a renovação acaba antes da mudança.
    Rules((SUSPENSION, unlinked))


def test_changing_what_ended_a_suspension_is_refused() -> None:
    changed = replace(
        REPLACED, id="tres", altered=REVOCATION.by, by=mark("aurora-ata-3", "até junho"), start=TODAY
    )
    with pytest.raises(InvalidRule, match="dois e tres"):
        Rules((SUSPENSION, REVOCATION, changed))


@pytest.mark.parametrize("last_type", ["ata", "ata_restrita"])
def test_a_suspended_new_rule_comes_back_only_when_that_is_known(
    three_sources: dict[str, Library], last_type: str
) -> None:
    library = pool()
    publish(library, "aurora", "aurora-ata-2", "ata", "Agora a piscina abre das 10h às 18h.")
    publish(library, "aurora", "aurora-ata-3", last_type, "A piscina está pronta: acabou a suspensão.")
    last = mark("aurora-ata-3", "acabou a suspensão")
    ended = change(ChangeKind.REVOKES, id="tres", altered=SECOND, by=last, start=ENDED_ON)
    rules = Rules((REPLACED, SUSPENDED_LATER, ended))
    wanted = mark("aurora-ata", "piscina")
    shown = material(library, rules, wanted)
    if last_type == "ata":
        assert shown[0].text == NEW_TEXT and not shown[0].notices
    else:
        assert shown[0].notices == (Notice(NoticeKind.UNCONFIRMED),)
        assert shown == material(three_sources["public"], rules, wanted)
    replaced = replace(ended, kind=ChangeKind.REPLACES, altered=REPLACED.altered, replaces="dois")
    [found, *_] = material(library, Rules((REPLACED, SUSPENDED_LATER, replaced)), wanted)
    assert "das 9h às 20h" not in found.text


def test_the_new_rule_tells_when_it_will_be_suspended() -> None:
    library = pool()
    publish(library, "aurora", "aurora-ata-2", "ata", "Agora a piscina abre das 10h às 18h.")
    rules = Rules((REPLACED, SUSPENDED_LATER))
    [found] = material(library, rules, REPLACED.by, today=START)
    assert found.notices == (Notice(NoticeKind.WILL_CHANGE, REPLACED.by.text, date(2026, 11, 1), END),)


def test_marks_that_cross_in_the_document_take_the_documents_out_of_the_search() -> None:
    crossing = replace(SUSPENDED_LATER, replaces=None, altered=mark("aurora-regimento", "das 8h às"))
    first = replace(REPLACED, altered=mark("aurora-regimento", "abre das 8h"))
    rules = Rules((first, crossing))
    library = pool()
    publish(library, "aurora", "aurora-ata-2", "ata", "Agora a piscina abre das 10h às 18h.")
    search = Search(library, WordRanker(), rules)
    assert search.find(RESIDENT, TODAY, "piscina").chunks == ()
    keys = [record.key for record in library.documents_for(DIRECTOR, TODAY)]
    opened = {key: library.read(DIRECTOR, TODAY, key) for key in keys}
    lost = rules.lost({key: document.version for key, document in opened.items() if document})
    assert {mark.key for mark in lost} == set(keys)
    # Em lugares diferentes do documento, as mesmas palavras não atrapalham.
    separate = "A piscina abre das 8h em diante. A sauna funciona das 8h às 22h."
    publish(library, "aurora", "aurora-regimento", "regimento", separate)
    assert len(search.find(RESIDENT, TODAY, "piscina").chunks) == 3


def test_equal_labels_side_by_side_appear_once() -> None:
    [found, _] = material(
        suspended_pool(), Rules((SUSPENSION, ENDINGS["revoked"])), mark("aurora-ata", "obras"), today=TODAY
    )
    assert found.text.count("[texto revogado]") == 1
    other = replace(REPLACED, id="dois", altered=mark("aurora-regimento", "Crianças entram"))
    touching = replace(REPLACED, altered=mark("aurora-regimento", "das 8h às 22h."))
    [found, _] = material(pool(), Rules((touching, other)), mark("aurora-regimento", "piscina"))
    assert found.text == "A piscina abre [texto alterado por outra regra] acompanhadas."


def test_a_doubt_with_a_restricted_origin_or_over_a_changed_text_keeps_the_mark() -> None:
    doubt = DoubtfulRule(mark("aurora-regimento", "abre das 8h"), mark("aurora-ata", "assembleia"))
    wanted = mark("aurora-regimento", "piscina")
    [alone] = material(pool("ata_restrita"), Rules((), (doubt,)), wanted)
    assert alone.text == OLD_TEXT
    assert alone.notices == (Notice(NoticeKind.DOUBTFUL, "abre das 8h"),)
    found, _ = material(pool(), Rules((change(),), (doubt,)), wanted)
    assert NoticeKind.DOUBTFUL in kinds(found)
    assert "das 8h" not in everything((found,))


LONG_SECTION = "A piscina é de todos. " * 150


def read_section(content: bytes) -> Document:
    heading, body = content.decode().split("\n")
    blocks = (Block("heading", heading, 1, 0), Block("text", body, 1, 1))
    return Document("hash", (Page(1, content.decode()),), blocks, ())


@pytest.mark.parametrize("marked", ["das 8h às 22h", "às 22h A piscina"])
@pytest.mark.parametrize("side", ["altered", "by", "doubtful", "origin"])
def test_a_marked_text_in_a_section_title_takes_the_document_out(side: str, marked: str) -> None:
    library = Library(MemoryStore(), 2000, read_section)
    publish(library, "aurora", "aurora-regimento", "regimento", f"Uso das 8h às 22h\n{LONG_SECTION}")
    publish(library, "aurora", "aurora-ata", "ata", "Decisão\nA piscina abre das 9h às 20h.")
    title, other = mark("aurora-regimento", marked), mark("aurora-ata", "das 9h às 20h")
    rules = {
        "altered": Rules((change(altered=title, by=other),)),
        "by": Rules((change(altered=other, by=title),)),
        "doubtful": Rules((), (DoubtfulRule(title),)),
        "origin": Rules((), (DoubtfulRule(other, title),)),
    }[side]
    found = Search(library, WordRanker(), Rules()).find(RESIDENT, TODAY, "piscina").chunks
    parts = [chunk for chunk in found if chunk.document_id == "aurora-regimento"]
    # O segundo trecho leva o título da seção, mas não tem o texto marcado.
    assert len(parts) > 1 and any(chunk.section and "8h" not in chunk.text for chunk in parts)
    kept = Search(library, WordRanker(), rules).find(RESIDENT, TODAY, "piscina").chunks
    assert {chunk.document_id for chunk in kept} == {"aurora-ata"}
    assert CurrentRules(library, rules).build(RESIDENT, TODAY, parts) == ()
    document = library.read(DIRECTOR, TODAY, title.key)
    assert document and title in rules.lost({title.key: document.version})


def test_a_marked_text_in_the_document_title_takes_the_document_out() -> None:
    library = library_with(("aurora", "aurora-regimento", "regimento", "Documento da piscina."))
    for text, expected in (("Documento", 0), ("da piscina", 1)):
        rules = Rules((), (DoubtfulRule(mark("aurora-regimento", text)),))
        found = Search(library, WordRanker(), rules).find(RESIDENT, TODAY, "piscina").chunks
        assert len(found) == expected


@pytest.mark.parametrize("kind", ["inclui", "substitui"])
@pytest.mark.parametrize("unconfirmed", [False, True])
def test_a_link_to_a_change_that_is_not_loaded_is_refused(
    tmp_path: Path, kind: str, unconfirmed: bool
) -> None:
    second = sheet_change(
        id="dois", tipo=kind, inicio=TODAY, substitui_alteracao="um" if unconfirmed else "umm"
    )
    second["por"] = {"documento": "ata", "trecho": "das 10h às 18h"}
    second["alterado"] = {"documento": "ata", "trecho": None if kind == "inclui" else "assembleia decidiu"}
    first = sheet_change(confirmada_por=None if unconfirmed else "responsável")
    add_sheet(tmp_path, alteracoes=[first, second])
    with pytest.raises(InvalidRule, match="dois: um"):
        load_rules(tmp_path)


def test_a_document_that_lost_a_marked_text_leaves_the_search() -> None:
    library = pool()
    rules = Rules((change(),))
    search = Search(library, WordRanker(), rules)

    def found() -> list[str]:
        return sorted(c.document_id for c in search.find(RESIDENT, TODAY, "piscina").chunks)

    assert found() == ["aurora-ata", "aurora-regimento"]
    # Repetido, o texto marcado também não pode ser ligado com certeza.
    for text in ("A piscina abre das 7h às 21h.", f"{OLD_TEXT} A piscina infantil, das 8h às 22h."):
        publish(library, "aurora", "aurora-regimento", "regimento", text)
        assert found() == ["aurora-ata"]
    publish(library, "aurora", "aurora-regimento", "regimento", OLD_TEXT)
    publish(library, "aurora", "aurora-ata", "ata", "A piscina foi pintada.")
    assert found() == ["aurora-regimento"]
    [old] = regulation(library, change())
    assert old.notices == (Notice(NoticeKind.UNCONFIRMED),)


def test_line_breaks_do_not_matter_but_part_of_a_number_does() -> None:
    wanted = mark("a", "6h às 22h")
    assert wanted.spans("das 6h\nàs  22h.")
    assert not wanted.spans("das 16h às 22h") and not wanted.spans("das 6h às 22h30")


def sheet_change(**changes: Any) -> dict[str, Any]:
    return {
        "id": "um",
        "tipo": "substitui",
        "alterado": {"documento": "regimento", "trecho": "das 8h às 22h"},
        "por": {"documento": "ata", "trecho": "das 9h às 20h"},
        "inicio": START,
        "fim": None,
        "confirmada_por": "responsável",
        **changes,
    }


def add_sheet(folder: Path, **items: Any) -> None:
    files = {"regimento": make_pdf(lines("Abre das 7h às 21h.")), "ata": make_pdf(lines("Das 9h às 20h."))}
    add_building(folder, "a", [], files)
    documents = [entry("regimento", "regimento"), entry("ata")]
    sheet = {"predio": {"codigo": "a"}, "documentos": documents, **items}
    (folder / "pasta-a" / "ficha.yaml").write_text(yaml.safe_dump(sheet), encoding="utf-8")


def test_a_lost_text_appears_in_the_report(tmp_path: Path) -> None:
    add_sheet(tmp_path, alteracoes=[sheet_change(por={"documento": "sumiu", "trecho": "das 9h às 20h"})])
    assert main([str(tmp_path)], LOCAL, tmp_path) == 0
    report = (tmp_path / "ingestion.md").read_text(encoding="utf-8")
    section = report.split("## Fora da busca até uma pessoa conferir")[1].split("##")[0]
    assert "| a | regimento | das 8h às 22h |" in section
    assert "| a | sumiu | das 9h às 20h |" in section


def test_only_what_a_person_confirmed_is_loaded(tmp_path: Path) -> None:
    doubt = {"documento": "regimento", "trecho": "das 8h", "origem": None}
    add_sheet(
        tmp_path,
        alteracoes=[sheet_change(), sheet_change(id="dois", confirmada_por=None)],
        validade_em_duvida=[{**doubt, "marcada_por": "responsável"}, doubt],
    )
    rules = load_rules(tmp_path)
    assert [item.id for item in rules.changes] == ["um"]
    assert rules.doubtful == (DoubtfulRule(Mark(DocumentKey("a", "regimento"), "das 8h")),)


@pytest.mark.parametrize(
    "wrong",
    [
        {"tipo": "altera"},
        {"tipo": "suspende"},
        {"tipo": "inclui"},
        {"alterado": {"documento": "regimento", "trecho": None}},
        {"por": None},
        {"inicio": "logo"},
        {"fim": "depois"},
    ],
)
def test_an_incomplete_confirmed_change_stops_the_command(
    tmp_path: Path, wrong: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    add_sheet(tmp_path, alteracoes=[sheet_change(**wrong)])
    with pytest.raises(InvalidRule):
        load_rules(tmp_path)
    assert main([str(tmp_path)], LOCAL, tmp_path / "reports") == 2
    assert "incompleta" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()


def test_a_sequence_out_of_order_is_refused() -> None:
    with pytest.raises(InvalidRule):
        Rules((change(), change(id="dois", replaces="um")))


def opening_of(library: Library, name: str) -> Mark:
    document = library.read(DIRECTOR, TODAY, DocumentKey(name.split("-")[0], name))
    assert document
    return mark(name, document.version.chunks[0].text)


@pytest.mark.parametrize(
    ("name", "kept"),
    [
        ("aurora-aditivo-elevadores-1", "Permanecem inalteradas as demais cláusulas"),
        ("mirante-aditivo-portaria-remota-1", "as demais cláusulas permanecem como estão"),
        ("porto-aditivo-antena-1", "O que não foi alterado por este documento continua valendo"),
    ],
)
def test_the_opening_of_an_amendment_brings_its_clauses(corpus: Corpus, name: str, kept: str) -> None:
    library, rules, _ = corpus
    opening = opening_of(library, name)
    passages = material(library, rules, opening, who=DIRECTOR)
    assert opening.spans(passages[0].text) and {p.key for p in passages} == {opening.key}
    document = library.read(DIRECTOR, TODAY, opening.key)
    assert document
    clauses = [chunk.id for chunk in document.version.chunks if chunk.section]
    assert [p.id for p in passages[1:]] == clauses
    assert kept in everything(passages)
    # Quem não lê o aditivo não recebe as cláusulas.
    assert material(library, rules, opening, who=person("morador", name.split("-")[0])) == ()


def test_the_opening_of_another_document_comes_alone(corpus: Corpus) -> None:
    library, rules, _ = corpus
    opening = opening_of(library, "aurora-contrato-elevadores")
    assert len(material(library, rules, opening, who=DIRECTOR)) == 1


def test_an_item_brings_its_neighbors_of_the_same_section(corpus: Corpus) -> None:
    library, rules, _ = corpus
    covered = mark("aurora-apolice-2026", "Estão cobertos os danos causados às partes comuns")
    passages = material(library, rules, covered, who=DIRECTOR)
    assert len(passages) == 2 and passages[0].section == passages[1].section
    assert "o conserto da própria tubulação" in passages[1].text
    both = material(library, rules, covered, mark("aurora-apolice-2026", "Não estão cobertos"), who=DIRECTOR)
    assert [p.id for p in both[:2]] == [p.id for p in passages]
    assert len(both) == len({p.id for p in both})


def test_a_neighbor_with_an_old_rule_follows_the_current_rules(corpus: Corpus) -> None:
    library, rules, _ = corpus
    checked = 0
    for item in rules.changes:
        if item.altered is None:
            continue
        [old] = chunks_with(library, item.altered)
        document = library.read(DIRECTOR, TODAY, item.altered.key)
        assert document
        for chunk in document.version.chunks:
            if chunk.section and chunk.section == old.section and abs(chunk.order - old.order) == 1:
                passages = CurrentRules(library, rules).build(DIRECTOR, TODAY, [chunk])
                [neighbor] = [p for p in passages if p.id == old.id]
                assert item.altered.text not in neighbor.text and neighbor.notices, item.id
                checked += 1
    assert checked
