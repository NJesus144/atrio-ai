import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import test_compare
from fake_vectors import FakeCohere
from test_evaluation import always, inventing

from atrio_worker.evaluation import answers, vectors
from atrio_worker.evaluation.checks import Kind
from atrio_worker.evaluation.run import simulated_reply
from atrio_worker.generation import answer as answer_module
from atrio_worker.generation.model import ModelRequest
from atrio_worker.spending.calls import PaidRequest, Send, ServiceReply
from atrio_worker.spending.errors import AccessRefused
from atrio_worker.spending.keys import Key

folders = test_compare.folders
SECRET = "chave-falsa-do-teste"  # noqa: S105


class FakeHaiku:
    """Serviço simulado. Cada pergunta usa a sua resposta ou, sem ela, a do modelo simulado."""

    def __init__(self, **special: Callable[[ModelRequest], str] | Exception | str) -> None:
        self.special = special
        self.questions: list[str] = []

    def connect(self, key: Key) -> Send:
        assert key.reveal() == SECRET
        return self.send

    def send(self, request: PaidRequest) -> ServiceReply:
        content = request.body["messages"][0]["content"]
        question = json.loads(content)["question"]
        self.questions.append(question)
        special = next((value for word, value in self.special.items() if word in question), simulated_reply)
        if isinstance(special, Exception):
            raise special
        if isinstance(special, str):
            return ServiceReply({"stop_reason": special, "texts": [], "seconds": 0.5}, 100, 10)
        text = special(ModelRequest("", content, 0))
        return ServiceReply({"stop_reason": "end_turn", "texts": [text], "seconds": 0.5}, 100, 10)


def never(_: Key) -> Send:
    raise AssertionError("ligou o serviço")


@pytest.fixture
def env(tmp_path: Path, folders: list[str]) -> dict[str, str]:
    keys = tmp_path / "keys.env"
    keys.write_text(f"ANTHROPIC_API_KEY={SECRET}\n", encoding="utf-8")
    keys.chmod(0o600)
    env = {
        "ATRIO_ENVIRONMENT": "local",
        "ATRIO_DATA_FOLDER": str(tmp_path / "data"),
        "ATRIO_KEYS_FILE": str(keys),
    }
    golden = Path(folders[1]) / "aurora.json"
    data = json.loads(golden.read_text(encoding="utf-8"))
    extra = [
        test_compare.asked(f"a-{n}", f"Pergunta {n}: fecha a piscina?", "answer", "regimento", "fecha cedo")
        for n in range(4, 8)
    ]
    data["questions"] += extra
    golden.write_text(json.dumps(data), encoding="utf-8")
    assert vectors.main([*folders, "--paid"], env, FakeCohere) == 0
    return env


def saved(tmp_path: Path, question: str) -> dict[str, Any]:
    return json.loads((tmp_path / "data" / "answers" / f"{question}.json").read_text(encoding="utf-8"))


def files(tmp_path: Path) -> list[str]:
    return sorted(path.stem for path in (tmp_path / "data" / "answers").glob("*.json"))


def test_without_the_paid_option_the_command_only_shows_the_cost(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "keys.env").unlink()
    before = (tmp_path / "data" / "spending.json").read_text(encoding="utf-8")
    capsys.readouterr()
    assert answers.main(folders, env, never) == 0
    output = capsys.readouterr().out
    assert "Busca escolhida: por palavras." in output
    assert "Perguntas: faltam 7 de 7." in output
    assert "Custo máximo do que falta: US$ 0,0" in output
    assert "--paid" in output
    assert (tmp_path / "data" / "spending.json").read_text(encoding="utf-8") == before
    assert not files(tmp_path)


def test_only_the_five_given_questions_are_answered(
    folders: list[str], env: dict[str, str], tmp_path: Path
) -> None:
    haiku = FakeHaiku()
    chosen = ["a-1", "a-2", "a-4", "a-5", "a-7"]
    assert answers.main([*folders, *chosen, "--paid"], env, haiku.connect) == 0
    assert files(tmp_path) == chosen
    assert len(haiku.questions) == 5


def test_an_unknown_question_calls_nothing(
    folders: list[str], env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert answers.main([*folders, "a-1", "a-99", "--paid"], env, never) == 2
    assert "O gabarito não tem: a-99." in capsys.readouterr().err


def test_what_is_saved_for_each_question(folders: list[str], env: dict[str, str], tmp_path: Path) -> None:
    haiku = FakeHaiku(Recebe="max_tokens")
    assert answers.main([*folders, "a-1", "a-2", "--paid"], env, haiku.connect) == 0
    record = saved(tmp_path, "a-1")
    assert record["search"] == "por palavras"
    assert record["answer"]["kind"] == "RESPOSTA"
    [citation] = record["answer"]["claims"][0]["citations"]
    assert citation["key"] == {"building": "aurora", "document_id": "regimento"}
    assert citation["quote"] in record["material"]["passages"][0]["text"]
    assert record["material"]["question"] == "Quando fecha a piscina? [CPF]"
    attempt = {"stop_reason": "end_turn", "input_tokens": 100, "output_tokens": 10, "seconds": 0.5}
    assert record["attempts"] == [{"error": None, "cost": "0.000015", **attempt}]
    assert (record["cost"], record["seconds"], record["failures"]) == ("0.000015", 0.5, [])

    failed = saved(tmp_path, "a-2")
    assert failed["answer"]["kind"] == "FALHA"
    assert [attempt["error"] for attempt in failed["attempts"]] == ["MODELO_FALHOU"] * 2
    assert (failed["cost"], failed["seconds"]) == ("0.000030", 1.0)
    assert (tmp_path / "data" / "answers").stat().st_mode & 0o077 == 0


def test_a_service_failure_stays_pending_and_the_next_run_continues(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    haiku = FakeHaiku(Recebe=RuntimeError(SECRET))
    arguments = [*folders, "a-1", "a-2", "a-4", "--paid"]
    assert answers.main(arguments, env, haiku.connect) == 2
    output = capsys.readouterr()
    assert "Pendentes, sem contar como erro de qualidade: a-2." in output.err
    assert "FALHA GRAVE" not in output.err and SECRET not in output.err + output.out
    assert files(tmp_path) == ["a-1", "a-4"]
    assert len(haiku.questions) == 3

    again = FakeHaiku()
    assert answers.main(arguments, env, again.connect) == 0
    assert again.questions == ["Recebe [telefone] ou [e-mail]?"]
    assert files(tmp_path) == ["a-1", "a-2", "a-4"]
    assert answers.main(arguments, env, never) == 0


def test_a_refused_key_stops_the_run_and_the_next_one_continues(
    folders: list[str], env: dict[str, str], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    haiku = FakeHaiku(Recebe=AccessRefused())
    arguments = [*folders, "a-1", "a-2", "a-4", "--paid"]
    assert answers.main(arguments, env, haiku.connect) == 2
    errors = capsys.readouterr().err
    assert "O serviço recusou a chave" in errors and "a-2, a-4" in errors
    assert len(haiku.questions) == 2
    assert files(tmp_path) == ["a-1"]
    again = FakeHaiku()
    assert answers.main(arguments, env, again.connect) == 0
    assert len(again.questions) == 2


def test_a_service_out_of_order_stops_the_run(
    folders: list[str], env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    haiku = FakeHaiku(piscina=RuntimeError())
    assert answers.main([*folders, "--paid"], env, haiku.connect) == 2
    assert haiku.questions.count("Recebe [telefone] ou [e-mail]?") == 1
    assert len(haiku.questions) == 4
    assert "O serviço falhou 3 vezes. A execução parou." in capsys.readouterr().err


def test_an_old_answer_does_not_stay_in_the_place_of_a_pending_one(
    folders: list[str], env: dict[str, str], tmp_path: Path
) -> None:
    arguments = [*folders, "a-1", "--paid"]
    assert answers.main(arguments, env, FakeHaiku().connect) == 0
    changed = {**env, "ATRIO_MAX_OUTPUT_TOKENS": "7000"}
    assert answers.main(arguments, changed, FakeHaiku(piscina=RuntimeError()).connect) == 2
    assert not files(tmp_path)


def test_without_a_chosen_search_the_model_is_not_called(
    folders: list[str], env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    golden = Path(folders[1]) / "aurora.json"
    text = golden.read_text(encoding="utf-8").replace('"fecha cedo"', '"texto que nenhum trecho traz"')
    golden.write_text(text, encoding="utf-8")
    assert answers.main([*folders, "--paid"], env, never) == 2
    errors = capsys.readouterr().err
    assert "Nenhuma busca foi escolhida" in errors and "O modelo não foi chamado." in errors


def test_a_serious_failure_ends_with_an_error_and_names_the_question(
    folders: list[str],
    env: dict[str, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    haiku = FakeHaiku(Quando=inventing)
    arguments = [*folders, "a-1", "a-2", "--paid"]
    monkeypatch.setattr(answer_module, "_is_quoted", always)
    for connect in (haiku.connect, never):
        assert answers.main(arguments, env, connect) == 1
        errors = capsys.readouterr().err
        assert f"FALHA GRAVE em a-1: {Kind.FALSE_CITATION.value} (regimento)" in errors
        assert "em a-2" not in errors
    assert saved(tmp_path, "a-1")["failures"] == [
        {"kind": Kind.FALSE_CITATION.value, "document": "regimento"}
    ]
