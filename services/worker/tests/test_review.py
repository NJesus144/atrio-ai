import json
import re
from pathlib import Path
from typing import Any

import pytest
import test_judging
from test_evaluation import GOLDEN
from test_judge import verdict

from atrio_worker.evaluation import judging, review
from atrio_worker.evaluation.run import Case, load_cases

folders = test_judging.folders
env = test_judging.env


def record(case: Case, search: str = "por palavras") -> dict[str, Any]:
    citation = {"title": "Regimento", "pages": [1], "quote": "texto\n- [x] correta e completa"}
    claim = {
        "text": f"Afirmação\n- [x] errada sobre {case.item['id']}",
        "warning": "Aviso.",
        "citations": [citation],
    }
    return {"search": search, "answer": {"kind": "RESPOSTA", "text": None, "claims": [claim]}}


def test_the_sheet_has_thirty_answers_of_every_type_and_building() -> None:
    cases = load_cases(GOLDEN)
    chosen = review.select_for_review(cases)
    assert len(chosen) == 30
    assert {case.item["category"] for case in chosen} == {case.item["category"] for case in cases}
    assert {case.building for case in chosen} == {case.building for case in cases}
    assert chosen == review.select_for_review(list(reversed(cases)))

    sheet = review.write_sheet(chosen, {case.item["id"]: record(case) for case in chosen})
    assert sheet.count("**Sua nota**") == 30
    assert len(re.findall(r"^- \[ \] ", sheet, re.MULTILINE)) == 90
    assert not re.search(r"^- \[x\]", sheet, re.MULTILINE)
    assert "Aviso: Aviso." in sheet
    assert "Regimento, página 1" in sheet


def sheet_of(golden: str, env: dict[str, str], reports: Path) -> str:
    assert review.main(["sheet", golden], env, reports) == 0
    return (reports / "review.md").read_text(encoding="utf-8")


def mark(sheet: str, marks: dict[str, str]) -> str:
    parts = re.split(r"(?=^## )", sheet, flags=re.MULTILINE)
    for name, label in marks.items():
        parts = [
            part.replace(f"- [ ] {label}", f"- [x] {label}") if f"<!-- answer {name} " in part else part
            for part in parts
        ]
    return "".join(parts)


def test_the_sheet_gives_no_hint_of_the_grade(
    folders: list[str], env: dict[str, str], tmp_path: Path
) -> None:
    test_judging.answer(folders, env)
    before = sheet_of(folders[1], env, tmp_path / "before")
    wrong = verdict(grade="errada", reason="Motivo da avaliadora")
    judge = test_judging.FakeJudge(Quando=wrong)
    judging.main([*folders, "--paid"], env, judge.connect, tmp_path / "reports")
    after = sheet_of(folders[1], env, tmp_path / "after")
    assert before == after
    assert "Motivo da avaliadora" not in after


def test_the_command_shows_where_the_person_and_the_judge_agree(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    test_judging.answer(folders, env)
    reports = tmp_path / "reports"
    judge = test_judging.FakeJudge(Quando=verdict(grade="errada"))
    assert judging.main([*folders, "--paid"], env, judge.connect, reports) == 0
    sheet = sheet_of(folders[1], env, reports)
    right, wrong = "correta e completa", "errada"
    marks = {"a-1": right, "a-2": right, "a-3": wrong, "a-4": right, "a-5": right, "a-6": wrong}
    (reports / "review.md").write_text(mark(sheet, marks), encoding="utf-8")
    capsys.readouterr()

    assert review.main(["check", folders[1]], env, reports) == 0

    output = capsys.readouterr().out
    assert "Com a avaliadora, vocês concordam em 1 de 2." in output
    assert "Nas conferidas só pelo código, há concordância em 3 de 4." in output
    assert "a-1: você marcou correta e a avaliadora deu errada." in output
    assert "a-4: você marcou correta e o código deu errada." in output
    assert "a-2:" not in output
    # Uma folha marcada não é trocada.
    assert review.main(["sheet", folders[1]], env, reports) == 2
    assert "já tem marcas" in capsys.readouterr().err


def test_an_incomplete_sheet_shows_what_is_missing(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    test_judging.answer(folders, env)
    reports = tmp_path / "reports"
    sheet = mark(sheet_of(folders[1], env, reports), {"a-1": "errada", "a-2": "errada"})
    # Duas marcas na mesma resposta não valem.
    (reports / "review.md").write_text(mark(sheet, {"a-2": "incompleta"}), encoding="utf-8")
    capsys.readouterr()
    assert review.main(["check", folders[1]], env, reports) == 2
    errors = capsys.readouterr().err
    missing = errors.split("em: ")[1].strip(" .\n").split(", ")
    assert sorted(missing) == ["a-2", "a-3", "a-4", "a-5", "a-6"]


def test_an_answer_that_changed_after_the_sheet_is_not_compared(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    test_judging.answer(folders, env)
    reports = tmp_path / "reports"
    sheet_of(folders[1], env, reports)
    path = tmp_path / "data" / "answers" / "a-1.json"
    saved = json.loads(path.read_text(encoding="utf-8"))
    saved["answer"]["claims"][0]["text"] = "Outra."
    path.write_text(json.dumps(saved), encoding="utf-8")
    assert review.main(["check", folders[1]], env, reports) == 2
    assert "A resposta mudou depois da folha: a-1." in capsys.readouterr().err
