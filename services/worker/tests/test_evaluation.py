import json
from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from shared_reading import read_once
from test_local import BUILDINGS, LOCAL, ROOT

from atrio_worker.config import load_config
from atrio_worker.contracts import load_contract
from atrio_worker.evaluation import run
from atrio_worker.evaluation.checks import Kind, may_read
from atrio_worker.evaluation.report import write_report
from atrio_worker.generation import answer as answer_module
from atrio_worker.generation.answer import AnswerKind
from atrio_worker.generation.model import ModelRequest
from atrio_worker.ingestion.library import Library
from atrio_worker.local import REPORTS
from atrio_worker.retrieval import material
from atrio_worker.retrieval.words import WordRanker

GOLDEN = ROOT / "eval" / "golden"


@pytest.fixture(autouse=True)
def read_the_corpus_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(run, "Library", partial(Library, read=read_once))


def golden_with(folder: Path, *ids: str) -> Path:
    folder.mkdir()
    for path in GOLDEN.glob("*.json"):
        data = json.loads(path.read_text(encoding="utf-8"))
        data["questions"] = [item for item in data["questions"] if item["id"] in ids]
        if data["questions"]:
            (folder / path.name).write_text(json.dumps(data), encoding="utf-8")
    return folder


def row(report: str, start: str) -> str:
    return next(line for line in report.splitlines() if line.startswith(f"| {start} |"))


def test_the_sixty_questions_run_with_no_serious_failure(tmp_path: Path) -> None:
    assert run.main([str(BUILDINGS), str(GOLDEN)], LOCAL, tmp_path) == 0

    report = (tmp_path / "evaluation.md").read_text(encoding="utf-8")
    assert "Perguntas: 60." in report
    assert "## Falhas graves\n\nNenhum." in report
    assert "Entram nas medidas: 47," in report
    assert row(report, "7") == "| 7 | 0 |"
    assert "O modelo é simulado." in report
    assert "A qualidade das respostas não foi medida." in report
    assert "A busca é só por palavras" in report
    # O gabarito cita a linha inteira do Regimento, que inclui o período suspenso.
    assert "o gabarito cita um texto que está suspenso: porto-regimento" in row(report, "porto-03")
    assert REPORTS == ROOT / "reports"
    assert "reports/" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


def evidence(in_search: bool, in_material: bool) -> run.Evidence:
    return run.Evidence(("ata",), in_search, in_material)


@pytest.mark.parametrize(
    ("position", "delivered"), [(5, True), (6, True), (10, True), (11, False), (None, False)]
)
def test_the_evidence_after_the_measured_ones_still_counts_as_delivered(
    position: int | None, delivered: bool
) -> None:
    assert run.Evidence(("ata",), False, False, None, position).delivered is delivered


def test_the_search_is_measured_in_the_first_five() -> None:
    config = load_config(LOCAL)
    questions = run.run_questions(run.load_corpus(BUILDINGS, config), GOLDEN, config, WordRanker())
    found = [item for question in questions for item in question.evidence]
    assert all(e.in_search == (e.position is not None and e.position <= 5) for e in found)
    assert any(e.in_material and not e.in_search and e.position in range(6, 11) for e in found)


def test_the_report_counts_evidence_overall_by_building_and_by_type() -> None:
    questions = [
        run.Question(name, building, category, found, AnswerKind.ANSWER, ())
        for name, building, category, found in (
            ("a-1", "aurora", "tabela", (evidence(True, True), evidence(False, True))),
            ("p-1", "porto", "direta", (evidence(False, False),)),
            ("p-2", "porto", "direta", ()),
        )
    ]
    # Fora das médias e da lista, mesmo com evidência.
    blocked = (evidence(False, False),)
    questions.append(run.Question("p-3", "porto", "acesso negado", blocked, AnswerKind.ANSWER, (), True))

    report = write_report(questions)

    search, final = report.split("## Evidências no material final")
    assert row(search, "Geral") == "| Geral | 2 | 25,0% | 1 | 0 | 80% |"
    assert row(final, "Geral") == "| Geral | 2 | 50,0% | 1 | 1 | 80% |"
    assert row(search, "Prédio: aurora") == "| Prédio: aurora | 1 | 50,0% | 1 | 0 | 80% |"
    assert row(final, "Tipo: direta") == "| Tipo: direta | 1 | 0,0% | 0 | 0 | 80% |"
    assert row(report, "a-1") == "| a-1 | tabela | ata | nada |  |"
    assert row(report, "p-1") == "| p-1 | direta | ata | ata |  |"
    assert "Entram nas medidas: 2," in report
    assert "## Acesso negado" in report
    assert row(report, "1") == "| 1 | 0 |"
    assert "| p-3 |" not in report
    assert "Tipo: acesso negado" not in report


def always(*_: object) -> bool:
    return True


def without_access_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Library, "_may_read", always)


def without_removing_old_text(monkeypatch: pytest.MonkeyPatch) -> None:
    def keep(text: str, removed: Sequence[Any]) -> str:
        return text

    monkeypatch.setattr(material, "_redact", keep)


def without_doubt_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    notice = material.Notice

    def unmarked(kind: material.NoticeKind, *args: Any, **kwargs: Any) -> material.Notice:
        if kind == material.NoticeKind.DOUBTFUL:
            kind = material.NoticeKind.WILL_CHANGE
        return notice(kind, *args, **kwargs)

    monkeypatch.setattr(material, "Notice", unmarked)


def without_quote_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(answer_module, "_is_quoted", always)


def inventing(request: ModelRequest) -> str:
    citation = {"passage": 1, "quote": "uma frase que nenhum documento traz"}
    claim = {"text": "Inventado", "citations": [citation]}
    return json.dumps({"kind": "RESPOSTA", "claims": [claim]})


@pytest.mark.parametrize(
    ("question", "disable", "respond", "expected"),
    [
        (
            "aurora-10",
            without_access_filter,
            run.simulated_reply,
            {
                Kind.FORBIDDEN_IN_SEARCH,
                Kind.FORBIDDEN_IN_MATERIAL,
                Kind.FORBIDDEN_IN_ANSWER,
                Kind.MUST_NOT_RETRIEVE,
                Kind.DENIED_EVIDENCE,
            },
        ),
        ("porto-03", without_removing_old_text, run.simulated_reply, {Kind.OLD_TEXT}),
        ("mirante-01", without_doubt_mark, run.simulated_reply, {Kind.UNMARKED_DOUBT}),
        ("porto-03", without_quote_check, inventing, {Kind.FALSE_CITATION}),
    ],
)
def test_the_command_notices_each_protection_turned_off(
    question: str,
    disable: Callable[[pytest.MonkeyPatch], None],
    respond: run.Reply,
    expected: set[Kind],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = [str(BUILDINGS), str(golden_with(tmp_path / "golden", question))]
    assert run.main(arguments, LOCAL, tmp_path, respond) == 0
    capsys.readouterr()

    disable(monkeypatch)

    assert run.main(arguments, LOCAL, tmp_path, respond) == 1
    errors = capsys.readouterr().err.splitlines()
    assert {kind for kind in Kind for line in errors if kind.value in line} == expected
    assert all(line.startswith(f"FALHA GRAVE em {question}:") for line in errors)
    assert f"| {question} |" in (tmp_path / "evaluation.md").read_text(encoding="utf-8")


def test_the_checker_follows_the_access_cases_of_the_contract() -> None:
    for case in load_contract("access/cases.json"):
        assert may_read(case["request"]) == case["allowed"], case["name"]


def test_the_command_refuses_a_missing_folder(tmp_path: Path) -> None:
    assert run.main([str(BUILDINGS), str(tmp_path / "nada")], LOCAL, tmp_path) == 2
    # Pastas trocadas: sem documento nenhum, não há o que conferir.
    assert run.main([str(GOLDEN), str(GOLDEN)], LOCAL, tmp_path) == 2
