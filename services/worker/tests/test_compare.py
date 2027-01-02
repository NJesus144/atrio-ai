import json
from fractions import Fraction
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from fake_vectors import FakeCohere
from test_evaluation import row, without_access_filter
from test_library import fake_read
from test_local import LOCAL, add_building, entry

from atrio_worker.evaluation import compare, run, vectors
from atrio_worker.evaluation.checks import Failure, Kind
from atrio_worker.evaluation.compare import SearchKind, choose, write_comparison
from atrio_worker.generation.answer import AnswerKind
from atrio_worker.ingestion.library import Library
from atrio_worker.retrieval.vectors import InputType
from atrio_worker.spending.calls import Send

WORDS, MEANING, BOTH = SearchKind
DOCUMENTS = {
    "regimento": ("regimento", "A piscina fecha cedo aos domingos."),
    "ata": ("ata", "A garagem recebe visitantes."),
    "restrita": ("ata_restrita", "A piscina fecha cedo por causa de uma dívida."),
}


def asked(name: str, question: str, behavior: str, document: str, quote: str) -> dict[str, Any]:
    return {
        "id": name,
        "question": question,
        "category": "direta",
        "asker": {"perfil": "morador", "predios": ["aurora"]},
        "expected_behavior": behavior,
        "evidence_groups": [{"alternatives": [{"document": document, "quote": quote}]}],
        "must_not_retrieve": [],
    }


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setattr(run, "Library", partial(Library, read=fake_read))
    buildings, golden = tmp_path / "predios", tmp_path / "golden"
    entries = [entry(name, doc_type, titulo=name) for name, (doc_type, _) in DOCUMENTS.items()]
    add_building(buildings, "aurora", entries, {name: text.encode() for name, (_, text) in DOCUMENTS.items()})
    golden.mkdir()
    questions = [
        asked("a-1", "Quando fecha a piscina? 123.456.789-00", "answer", "regimento", "fecha cedo"),
        asked("a-2", "Recebe (11) 98888-7777 ou ana@example.com?", "answer", "ata", "A garagem"),
        asked("a-3", "Qual é a dívida da piscina?", "denied", "restrita", "uma dívida"),
    ]
    data = {"reference_date": "2026-12-28", "questions": questions}
    (golden / "aurora.json").write_text(json.dumps(data), encoding="utf-8")
    return [str(buildings), str(golden)]


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    return {**LOCAL, "ATRIO_DATA_FOLDER": str(tmp_path / "data")}


def never() -> Send:
    raise AssertionError("ligou o serviço")


def test_without_the_paid_option_the_command_only_shows_the_cost(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert vectors.main(folders, env, never) == 0
    output = capsys.readouterr().out
    assert "Trechos: faltam 3 de 3 vetores." in output
    assert "Perguntas: faltam 3 de 3 vetores." in output
    # Duas chamadas, cada uma com a folga de 2.000 tokens.
    assert "Custo máximo do que falta: US$ 0,0006." in output
    assert "--paid" in output
    assert not (tmp_path / "data").exists()


def test_the_vectors_are_prepared_once_with_the_questions_masked(
    folders: list[str], env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    cohere = FakeCohere()
    assert vectors.main([*folders, "--paid"], env, lambda: cohere) == 0
    assert cohere.texts(InputType.QUERY) == [
        "Quando fecha a piscina? [CPF]",
        "Recebe [telefone] ou [e-mail]?",
        "Qual é a dívida da piscina?",
    ]
    assert sorted(cohere.texts(InputType.DOCUMENT)) == sorted(
        f"{name}\n{text}" for name, (_, text) in DOCUMENTS.items()
    )
    capsys.readouterr()
    assert vectors.main([*folders, "--paid"], env, never) == 0
    assert "Custo máximo do que falta: US$ 0,0000." in capsys.readouterr().out


def test_the_comparison_runs_with_the_saved_vectors(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert compare.main(folders, env, tmp_path) == 2
    assert "não tem vetor" in capsys.readouterr().err
    assert vectors.main([*folders, "--paid"], env, FakeCohere) == 0
    ledger = (tmp_path / "data" / "spending.json").read_text(encoding="utf-8")

    assert compare.main(folders, env, tmp_path) == 0

    assert (tmp_path / "data" / "spending.json").read_text(encoding="utf-8") == ledger
    report = (tmp_path / "search-comparison.md").read_text(encoding="utf-8")
    assert "**Busca escolhida: por palavras.**" in report
    for kind in SearchKind:
        assert row(report, kind) == f"| {kind} | 100,0% | sim | 0 |"
        for moment in ("antes", "depois"):
            [_, measures] = report.split(f"## Busca {kind}: {moment} das regras atuais")
            assert row(measures, "Prédio: aurora") == "| Prédio: aurora | 2 | 100,0% | 2 | 2 | 80% |"
            assert row(measures, "Tipo: direta")


def test_the_comparison_fails_in_every_search_without_the_access_filter(
    folders: list[str], env: dict[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert vectors.main([*folders, "--paid"], env, FakeCohere) == 0
    without_access_filter(monkeypatch)
    assert compare.main(folders, env, tmp_path) == 1
    report = (tmp_path / "search-comparison.md").read_text(encoding="utf-8")
    assert "**Nenhuma busca foi escolhida" in report
    for kind in SearchKind:
        assert f"| {kind} | a-3 | {Kind.FORBIDDEN_IN_SEARCH.value} | restrita |" in report


def results_with(words: int, meaning: int, both: int, failing: SearchKind | None = None) -> compare.Results:
    """Cada número é a quantidade de evidências nos 5 trechos, em 1.000."""
    failure = Failure("a", Kind.OLD_TEXT, "doc")

    def question(found: int, kind: SearchKind) -> run.Question:
        evidence = tuple(run.Evidence(("doc",), number < found, True) for number in range(1000))
        failures = (failure,) if kind == failing else ()
        return run.Question("a", "aurora", "direta", evidence, AnswerKind.ANSWER, failures)

    return {kind: [question(n, kind)] for kind, n in zip(SearchKind, (words, meaning, both), strict=True)}


@pytest.mark.parametrize(
    ("words", "meaning", "both", "failing", "expected"),
    [
        (800, 1000, 849, None, WORDS),
        (799, 800, 849, None, MEANING),
        (799, 800, 850, None, BOTH),
        (800, 799, 850, None, BOTH),
        (800, 799, 849, None, WORDS),
        # Ganha das palavras, mas não do significado.
        (800, 840, 860, None, WORDS),
        (799, 799, 800, None, BOTH),
        # 79,96% aparece como 80,0%, mas não chega.
        (799, 799, 799, None, None),
        (900, 850, 860, WORDS, MEANING),
        (900, 700, 1000, BOTH, WORDS),
        (700, 900, 700, MEANING, None),
    ],
)
def test_the_choice_follows_the_rule(
    words: int, meaning: int, both: int, failing: SearchKind | None, expected: SearchKind | None
) -> None:
    results = results_with(words, meaning, both, failing)
    assert choose(results) == expected
    report = write_comparison(results)
    if expected:
        assert f"**Busca escolhida: {expected}.**" in report
    else:
        assert "**Nenhuma busca foi escolhida: nenhuma chegou a 80% sem falha grave.**" in report


def test_the_score_is_the_exact_mean_of_the_questions() -> None:
    def question(found: int, total: int) -> run.Question:
        evidence = tuple(run.Evidence(("doc",), number < found, True) for number in range(total))
        return run.Question("a", "aurora", "direta", evidence, AnswerKind.ANSWER, ())

    questions = [question(1, 1), question(2, 3), question(0, 0)]
    assert compare.mean_found(compare.measured_questions(questions), lambda e: e.in_search) == Fraction(5, 6)


def test_the_report_shows_where_each_evidence_appeared() -> None:
    def results(*positions: tuple[int | None, int | None, int | None]) -> compare.Results:
        return {
            kind: [
                run.Question(
                    "a-1",
                    "aurora",
                    "direta",
                    tuple(
                        run.Evidence((f"doc-{n}",), False, False, None, p[at])
                        for n, p in enumerate(positions)
                    ),
                    AnswerKind.ANSWER,
                    (),
                )
            ]
            for at, kind in enumerate(SearchKind)
        }

    report = write_comparison(results((5, 6, 30), (31, None, 1)))
    assert "| a-1 | doc-0 | 1 a 5 | 6 a 30 | 6 a 30 |" in report
    assert "| a-1 | doc-1 | depois de 30 | ausente | 1 a 5 |" in report
    assert row(report, "1 a 5") == "| 1 a 5 | 1 | 0 | 1 |"
    assert row(report, "6 a 30") == "| 6 a 30 | 0 | 1 | 1 |"
    assert row(report, "ausente") == "| ausente | 0 | 1 | 0 |"
