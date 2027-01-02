import json
import os
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from functools import partial
from multiprocessing import get_context
from pathlib import Path
from threading import Event, Thread
from typing import Any

import pytest
from test_answers import ask, regulation
from test_local import ROOT

from atrio_worker.config import Config
from atrio_worker.generation.model import ModelRequest, SimulatedModel
from atrio_worker.spending import calls as calls_module
from atrio_worker.spending.__main__ import main
from atrio_worker.spending.calls import EXTRA_INPUT_TOKENS, PaidCalls, PaidRequest, Send, ServiceReply
from atrio_worker.spending.errors import AccessRefused, ServiceFailed, StopRun
from atrio_worker.spending.keys import KeyName
from atrio_worker.spending.prices import PRICES, Budget

HAIKU, JUDGE, EMBED = "claude-haiku-5-5", "gpt-6.2-sol", "us.cohere.embed-v4:0"
SECRET = "chave-falsa-do-teste"  # noqa: S105
REQUEST = PaidRequest(HAIKU, {"max_tokens": 1_000, "messages": "Olá"})


class Service:
    """Serviço simulado, que conta as chamadas."""

    def __init__(self, reply: ServiceReply | Exception | None = None) -> None:
        self.reply = reply or ServiceReply({"text": "Oi"}, 100, 10)
        self.calls = 0

    def __call__(self, request: PaidRequest) -> ServiceReply:
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


@pytest.fixture
def config(tmp_path: Path) -> Config:
    keys = tmp_path / "keys.env"
    keys.write_text(f"# chaves\nANTHROPIC_API_KEY={SECRET}\n", encoding="utf-8")
    keys.chmod(0o600)
    return Config("local", data_folder=tmp_path / "data", keys_file=keys)


def numbered(number: int) -> PaidRequest:
    return replace(REQUEST, body={**REQUEST.body, "number": number})


def spent(config: Config, budget: Budget = Budget.ANSWERS) -> Decimal:
    return PaidCalls(config).spent(budget)


def refuse(config: Config, request: PaidRequest, match: str, paid: bool = True) -> None:
    service = Service()
    with pytest.raises(StopRun, match=match):
        PaidCalls(config, paid).call(request, service)
    assert service.calls == 0


def test_the_ceilings_and_prices_are_exact() -> None:
    config = Config("local")
    assert (config.answers_ceiling, config.judge_ceiling) == (Decimal(1), Decimal(4))
    assert PRICES[EMBED].cost(1_000_000, 0) == Decimal("0.12")
    assert PRICES[HAIKU].cost(1, 1) == Decimal("0.0000006")
    assert PRICES[JUDGE].cost(1_000_000, 1_000_000) == Decimal(12)
    assert {name: price.budget for name, price in PRICES.items()} == {
        HAIKU: Budget.ANSWERS,
        EMBED: Budget.ANSWERS,
        JUDGE: Budget.JUDGE,
    }


def test_the_reservation_counts_the_bytes_the_extra_and_the_whole_output(config: Config) -> None:
    size = len('{"max_tokens": 1000, "messages": "Olá"}'.encode())
    expected = PRICES[HAIKU].cost(size + EXTRA_INPUT_TOKENS, 1_000)
    assert PaidCalls(config).max_cost(REQUEST) == expected


def test_a_call_that_may_pass_the_ceiling_is_not_made(config: Config) -> None:
    cost = PaidCalls(config).max_cost(REQUEST)
    refuse(replace(config, answers_ceiling=cost - Decimal("0.0000001")), REQUEST, "Teto de gasto")
    assert spent(config) == 0
    service = Service()
    PaidCalls(replace(config, answers_ceiling=cost), paid=True).call(REQUEST, service)
    assert service.calls == 1


def test_each_budget_has_its_own_ceiling(config: Config) -> None:
    limited = replace(config, answers_ceiling=Decimal(0))
    judge = PaidRequest(JUDGE, {"max_output_tokens": 100})
    refuse(limited, REQUEST, "Teto de gasto")
    PaidCalls(limited, paid=True).call(judge, Service())
    assert spent(config, Budget.JUDGE) == PRICES[JUDGE].cost(100, 10)
    assert spent(config) == 0


def test_the_spending_of_another_run_still_counts(config: Config) -> None:
    PaidCalls(config, paid=True).call(REQUEST, Service())
    paid = PRICES[HAIKU].cost(100, 10)
    assert spent(config) == paid
    cost = PaidCalls(config).max_cost(numbered(2))
    refuse(replace(config, answers_ceiling=cost + paid - Decimal("0.0000001")), numbered(2), "Teto de gasto")


def test_the_reservation_is_on_disk_before_the_call(config: Config) -> None:
    def look(request: PaidRequest) -> ServiceReply:
        assert spent(config) == PaidCalls(config).max_cost(request)
        return ServiceReply("Oi", 1, 1)

    PaidCalls(config, paid=True).call(REQUEST, look)
    assert spent(config) == PRICES[HAIKU].cost(1, 1)


@pytest.mark.parametrize("error", [RuntimeError("fora do ar"), KeyboardInterrupt()])
def test_a_failed_call_keeps_the_whole_reservation(config: Config, error: BaseException) -> None:
    def fail(_: PaidRequest) -> ServiceReply:
        raise error

    calls = PaidCalls(config, paid=True)
    for attempt in (1, 2):
        with pytest.raises((ServiceFailed, KeyboardInterrupt)):
            calls.call(REQUEST, fail)
        assert spent(config) == calls.max_cost(REQUEST) * attempt
    assert calls.saved(REQUEST) is None


@pytest.mark.parametrize("tokens", [(None, None), (100, None), (None, 10), (0, 0), (-1, 10), (True, 10)])
def test_a_reply_without_tokens_keeps_the_whole_reservation(config: Config, tokens: tuple[Any, Any]) -> None:
    calls = PaidCalls(config, paid=True)
    reply = calls.call(REQUEST, Service(ServiceReply("Oi", *tokens)))
    assert reply.cost == spent(config) == calls.max_cost(REQUEST)


def test_vectors_are_charged_only_by_the_input(config: Config) -> None:
    calls = PaidCalls(config, paid=True)
    calls.call(PaidRequest(EMBED, {"texts": ["a"]}), Service(ServiceReply([[0.1]], 50)))
    assert spent(config) == PRICES[EMBED].cost(50, 0)


def test_the_same_request_uses_the_saved_reply(config: Config) -> None:
    service = Service()
    first = PaidCalls(config, paid=True).call(REQUEST, service)
    before = spent(config)
    # Também sem execução paga e com o teto esgotado.
    again = PaidCalls(replace(config, answers_ceiling=Decimal(0))).call(REQUEST, service)
    assert again == first and again.body == {"text": "Oi"}
    assert (service.calls, spent(config)) == (1, before)


@pytest.mark.parametrize(
    "other",
    [replace(REQUEST, round=2), numbered(1), replace(REQUEST, body={**REQUEST.body, "max_tokens": 999})],
)
def test_another_round_or_parameter_is_another_call(config: Config, other: PaidRequest) -> None:
    service = Service()
    calls = PaidCalls(config, paid=True)
    calls.call(REQUEST, service)
    calls.call(other, service)
    assert service.calls == 2


@pytest.mark.parametrize("content", ["", '{"body": "cort', "{}", "[]"])
def test_an_unreadable_saved_reply_is_not_paid_again(config: Config, content: str) -> None:
    PaidCalls(config, paid=True).call(REQUEST, Service())
    [saved] = (config.data_folder / "replies").glob("*.json")
    saved.write_text(content, encoding="utf-8")
    refuse(config, REQUEST, "resposta guardada não pode ser lida")


def _spend(config: Config, log: Path, first: int) -> None:
    def send(_: PaidRequest) -> ServiceReply:
        with log.open("a", encoding="utf-8") as file:
            file.write("x")
        return ServiceReply("Oi", None)

    for number in range(first, first + 10):
        try:
            PaidCalls(config, paid=True).call(numbered(number), send)
        except StopRun:
            return


def test_runs_at_the_same_time_do_not_pass_the_ceiling_together(config: Config, tmp_path: Path) -> None:
    # Números com a mesma quantidade de dígitos: todos os pedidos custam o mesmo.
    limited = replace(config, answers_ceiling=PaidCalls(config).max_cost(numbered(100)) * 15)
    log = tmp_path / "log"
    with get_context("spawn").Pool(4) as pool:
        pool.map(partial(_spend, limited, log), (100, 200, 300, 400), chunksize=1)
    assert len(log.read_text(encoding="utf-8")) == 15
    assert spent(config) == limited.answers_ceiling


def test_the_same_request_at_the_same_time_is_paid_once(config: Config) -> None:
    started, finish = Event(), Event()
    sent: list[int] = []

    def slow(_: PaidRequest) -> ServiceReply:
        sent.append(1)
        started.set()
        finish.wait(5)
        return ServiceReply("Oi", 1, 1)

    runs = [Thread(target=PaidCalls(config, paid=True).call, args=(REQUEST, slow)) for _ in range(2)]
    runs[0].start()
    assert started.wait(5)
    runs[1].start()
    finish.set()
    for run in runs:
        run.join(5)
    assert len(sent) == 1


BROKEN = [
    "",
    "{",
    "[]",
    "{}",
    '{"calls": ""}',
    '{"calls": [{}]}',
    *(
        json.dumps({"calls": [{"id": "1", "model": HAIKU, "budget": budget, "cost": cost}]})
        for budget, cost in (("outro", "1"), ("answers", "NaN"), ("answers", "-1"), ("answers", 0.5))
    ),
]


@pytest.mark.parametrize("content", BROKEN)
def test_a_broken_ledger_stops_everything(config: Config, content: str) -> None:
    config.data_folder.mkdir()
    ledger = config.data_folder / "spending.json"
    ledger.write_text(content, encoding="utf-8")
    refuse(config, REQUEST, "registro de gastos não pode ser lido")
    assert ledger.read_text(encoding="utf-8") == content


def test_a_request_that_cannot_be_priced_is_refused(config: Config) -> None:
    refuse(config, PaidRequest("outro-modelo", {"max_tokens": 1}), "não tem preço")
    for limit in (None, 0, -1, "10"):
        refuse(config, PaidRequest(HAIKU, {"max_tokens": limit}), "máximo de saída")


@pytest.mark.parametrize(("model", "field"), [(HAIKU, "max_tokens"), (JUDGE, "max_output_tokens")])
def test_a_request_above_the_priced_size_is_refused(config: Config, model: str, field: str) -> None:
    limit = PRICES[model].max_input_tokens
    assert limit
    empty = len(json.dumps({field: 1, "text": ""}))
    fits = "a" * (limit - EXTRA_INPUT_TOKENS - empty)
    assert PaidCalls(config).max_cost(PaidRequest(model, {field: 1, "text": fits}))
    refuse(config, PaidRequest(model, {field: 1, "text": fits + "a"}), f"{limit} tokens de entrada")


def test_without_the_paid_option_nothing_is_called_and_no_key_is_read(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    def read(*_: object) -> None:
        raise AssertionError("leu as chaves")

    monkeypatch.setattr(calls_module, "read_key", read)
    refuse(config, REQUEST, "--paid", paid=False)
    with pytest.raises(StopRun, match="--paid"):
        PaidCalls(config).key(KeyName.ANTHROPIC)
    with pytest.raises(AssertionError, match="leu as chaves"):
        PaidCalls(config, paid=True).key(KeyName.ANTHROPIC)


def test_paid_calls_only_run_locally(config: Config) -> None:
    with pytest.raises(StopRun, match="ATRIO_ENVIRONMENT=local"):
        PaidCalls(replace(config, environment="dev"), paid=True)


def test_the_key_is_read_but_never_shown(config: Config) -> None:
    key = PaidCalls(config, paid=True).key(KeyName.ANTHROPIC)
    assert key.reveal() == SECRET
    assert SECRET not in f"{key} {key!r} {[key]}"
    with pytest.raises(StopRun, match="OPENAI_API_KEY") as missing:
        PaidCalls(config, paid=True).key(KeyName.OPENAI)
    assert SECRET not in str(missing.value)


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o620])
def test_a_key_file_open_to_others_is_refused(config: Config, mode: int) -> None:
    config.keys_file.chmod(mode)
    with pytest.raises(StopRun, match="Outro usuário"):
        PaidCalls(config, paid=True).key(KeyName.ANTHROPIC)


def test_a_key_file_of_another_user_is_refused(config: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    other = os.getuid() + 1
    monkeypatch.setattr(os, "getuid", lambda: other)
    with pytest.raises(StopRun, match="Outro usuário"):
        PaidCalls(config, paid=True).key(KeyName.ANTHROPIC)


def test_files_inside_the_repository_are_refused(config: Config, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(ROOT)
    for inside in (ROOT, ROOT / "services", ROOT / "services" / ".." / "eval", link):
        with pytest.raises(StopRun, match="fora do repositório"):
            PaidCalls(replace(config, keys_file=inside / "keys.env"), paid=True).key(KeyName.ANTHROPIC)
        with pytest.raises(StopRun, match="fora do repositório"):
            PaidCalls(replace(config, data_folder=inside / "data"))
    assert not (ROOT / "data").exists()


class LibraryError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"header x-api-key: {SECRET}")
        self.status_code = status_code


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (LibraryError(500), ServiceFailed),
        (LibraryError(401), AccessRefused),
        (LibraryError(403), AccessRefused),
        (AccessRefused(SECRET), AccessRefused),
    ],
)
def test_the_key_inside_a_library_error_does_not_leak(
    config: Config, capfd: pytest.CaptureFixture[str], error: Exception, expected: type[Exception]
) -> None:
    with pytest.raises(expected) as raised:
        PaidCalls(config, paid=True).call(REQUEST, Service(error))
    assert SECRET not in str(raised.value) + repr(raised.value)
    assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert SECRET not in "".join(capfd.readouterr())
    written = [path for path in config.data_folder.rglob("*") if path.is_file()]
    assert written and all(SECRET not in path.read_text(encoding="utf-8") for path in written)


def answering(config: Config, send: Send) -> SimulatedModel:
    def respond(_: ModelRequest) -> str:
        return PaidCalls(config, paid=True).call(REQUEST, send).body

    return SimulatedModel(respond)


def test_the_errors_of_the_service_are_not_a_model_failure(
    config: Config, capsys: pytest.CaptureFixture[str]
) -> None:
    stops: list[tuple[Config, Callable[[PaidRequest], ServiceReply], str]] = [
        (replace(config, answers_ceiling=Decimal(0)), Service(), "Teto de gasto"),
        (config, Service(LibraryError(401)), "recusou a chave"),
    ]
    for used, service, message in stops:
        model = answering(used, service)
        with pytest.raises(StopRun, match=message):
            ask(regulation(), model)
        assert len(model.requests) == 1
    model = answering(config, Service(LibraryError(500)))
    with pytest.raises(ServiceFailed):
        ask(regulation(), model)
    assert len(model.requests) == 1
    assert SECRET not in capsys.readouterr().out


def test_the_command_shows_what_is_left_without_key_or_network(
    config: Config, capsys: pytest.CaptureFixture[str]
) -> None:
    env = {
        "ATRIO_ENVIRONMENT": "local",
        "ATRIO_DATA_FOLDER": str(config.data_folder),
        "ATRIO_KEYS_FILE": str(config.keys_file.with_name("nao-existe")),
    }
    PaidCalls(config, paid=True).call(REQUEST, Service(ServiceReply("Oi", 1_000_000, 200_000)))
    assert main(env) == 0
    assert capsys.readouterr().out.splitlines() == [
        "Respostas e vetores: gasto US$ 0,2000 de US$ 1,00; faltam US$ 0,8000",
        "Avaliadora: gasto US$ 0,0000 de US$ 4,00; faltam US$ 4,0000",
    ]
    (config.data_folder / "spending.json").write_text("", encoding="utf-8")
    assert main(env) == 2
    assert "não pode ser lido" in capsys.readouterr().err
