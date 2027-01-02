import json
import logging
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx2
import pytest
from test_answers import FAILURE, ask, regulation, reply

from atrio_worker.config import Config
from atrio_worker.generation.answer import AnswerKind, ReplyError
from atrio_worker.generation.haiku import Haiku, NotSaved, connect
from atrio_worker.generation.request import INSTRUCTIONS
from atrio_worker.spending.calls import PaidCalls
from atrio_worker.spending.errors import AccessRefused, ServiceFailed, StopRun
from atrio_worker.spending.keys import Key
from atrio_worker.spending.prices import PRICES, Budget

SECRET = "chave-falsa-do-teste"  # noqa: S105
PRICE = PRICES["claude-haiku-5-5"]
THINKING = {"type": "thinking", "thinking": "", "signature": "assinatura"}


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def message(*content: dict[str, Any], stop_reason: str = "end_turn") -> dict[str, Any]:
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": list(content),
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1_000, "output_tokens": 200},
    }


VALID = message(THINKING, text(reply()))


class Network:
    """Fica no lugar da rede, abaixo da biblioteca. Repete a última resposta."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.status = 200
        self.headers: dict[str, str] = {}
        self.replies: list[Any] = [VALID]
        self.error: Exception | None = None

    def send(self, request: httpx2.Request) -> httpx2.Response:
        request.read()
        self.requests.append(request)
        if self.error:
            raise self.error
        body = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return httpx2.Response(self.status, json=body, headers=self.headers)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # Registra cada nome no monkeypatch, para `connect` não mudar o ambiente dos outros testes.
    for name in [name for name in os.environ if name.startswith("ANTHROPIC_")]:
        monkeypatch.delenv(name)


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    network = Network()

    def send(_: httpx2.HTTPTransport, request: httpx2.Request) -> httpx2.Response:
        return network.send(request)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", send)
    return network


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config("local", data_folder=tmp_path / "data")


def haiku(config: Config) -> Haiku:
    return Haiku(PaidCalls(config, paid=True), config, connect(Key(SECRET)))


def answer(config: Config, model: Haiku) -> Any:
    return ask(regulation(), model, config=config)


def spent(config: Config) -> Any:
    return PaidCalls(config).spent(Budget.ANSWERS)


def test_a_valid_reply_passes_the_same_checks(network: Network, config: Config) -> None:
    found = answer(config, haiku(config))
    assert found.kind == AnswerKind.ANSWER
    assert found.claims[0].citations[0].quote == "A piscina abre das 8h às 22h"
    assert spent(config) == PRICE.cost(1_000, 200)
    [request] = network.requests
    body = json.loads(request.content)
    content = json.loads(body["messages"][0].pop("content"))
    assert content["question"] == "Quando a piscina abre?"
    assert body == {
        "model": "claude-haiku-5-5",
        "max_tokens": 8_000,
        "system": INSTRUCTIONS,
        "messages": [{"role": "user"}],
        "output_config": {"effort": "medium"},
    }


def test_an_invented_quote_is_refused_and_tried_once_more(network: Network, config: Config) -> None:
    network.replies = [message(text(reply("A piscina abre das 7h às 23h"))), VALID]
    assert answer(config, haiku(config)).kind == AnswerKind.ANSWER
    first, second = (json.loads(request.content)["system"] for request in network.requests)
    assert first == INSTRUCTIONS and ReplyError.QUOTE in second.removeprefix(INSTRUCTIONS)


NO_ANSWER = {
    "refused": message(text(reply()), stop_reason="refusal"),
    "cut": message(text(reply()), stop_reason="max_tokens"),
    "only thinking": message(THINKING),
    "blank": message(text(" \n")),
    "empty": message(),
}


@pytest.mark.parametrize("body", NO_ANSWER.values(), ids=NO_ANSWER)
def test_a_reply_without_an_answer_is_a_model_failure(
    network: Network, config: Config, body: dict[str, Any]
) -> None:
    network.replies = [body]
    assert answer(config, haiku(config)) == FAILURE
    assert len(network.requests) == 2
    assert spent(config) == PRICE.cost(2_000, 400)
    # Retomada: o mesmo resultado, sem cobrar.
    assert answer(config, haiku(config)) == FAILURE
    assert len(network.requests) == 2


def test_the_second_attempt_can_recover_from_a_model_failure(network: Network, config: Config) -> None:
    network.replies = [NO_ANSWER["cut"], VALID]
    assert answer(config, haiku(config)).kind == AnswerKind.ANSWER
    assert answer(config, haiku(config)).kind == AnswerKind.ANSWER
    assert len(network.requests) == 2


@pytest.mark.parametrize(
    ("status", "error"),
    [(429, None), (500, None), (529, None), (307, None), (200, httpx2.ConnectError("x " + SECRET))],
)
def test_a_service_failure_is_not_a_model_failure(
    network: Network,
    config: Config,
    status: int,
    error: Exception | None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    network.status, network.error = status, error
    network.headers = {"location": "https://example.com/v1/messages", "x-should-retry": "true"}
    network.replies = [{"type": "error", "error": {"type": "api_error", "message": SECRET}}]
    with pytest.raises(ServiceFailed) as failed:
        answer(config, haiku(config))
    assert len(network.requests) == 1
    output = capsys.readouterr().out
    assert "SERVICO_FALHOU" in output and "MODELO_FALHOU" not in output
    assert SECRET not in str(failed.value) + output
    assert failed.value.__context__ is None


def test_a_service_failure_does_not_use_the_second_attempt(network: Network, config: Config) -> None:
    network.replies = [NO_ANSWER["cut"]]
    model = haiku(config)
    send = model.reply

    def fail_later(request: Any) -> str:
        network.status = 200 if not network.requests else 500
        return send(request)

    model.reply = fail_later  # type: ignore[method-assign]
    with pytest.raises(ServiceFailed):
        answer(config, model)
    network.status, network.replies = 200, [VALID]
    assert answer(config, haiku(config)).kind == AnswerKind.ANSWER
    assert len(network.requests) == 3


@pytest.mark.parametrize(
    ("status", "kind", "code"),
    [
        (400, "invalid_request_error", None),
        (401, "authentication_error", None),
        (402, "billing_error", None),
        (403, "permission_error", None),
        (404, "not_found_error", None),
        (429, "rate_limit_error", "enforced_spend_limit_reached"),
    ],
)
def test_a_refused_key_credit_or_model_stops_everything(
    network: Network, config: Config, status: int, kind: str, code: str | None
) -> None:
    details = {"error_code": code} if code else None
    network.status = status
    network.replies = [{"type": "error", "error": {"type": kind, "message": SECRET, "details": details}}]
    with pytest.raises(AccessRefused, match=f"crédito.*código {status}") as refused:
        answer(config, haiku(config))
    assert len(network.requests) == 1
    assert SECRET not in str(refused.value)
    assert refused.value.__context__ is None


def test_the_ceiling_stops_before_the_call(network: Network, config: Config) -> None:
    limited = replace(config, answers_ceiling=PRICE.cost(1, 1))
    with pytest.raises(StopRun, match="Teto de gasto"):
        answer(limited, haiku(limited))
    assert not network.requests


def test_the_environment_cannot_redirect_the_key_or_show_the_request(
    network: Network, config: Config, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    for name, value in {
        "ANTHROPIC_BASE_URL": "https://example.com",
        "ANTHROPIC_API_KEY": "outra-chave",
        "ANTHROPIC_AUTH_TOKEN": "outra-chave",
        "ANTHROPIC_CUSTOM_HEADERS": "Authorization: Bearer outra-chave\nX-Extra: sim",
    }.items():
        monkeypatch.setenv(name, value)
    for name in ("anthropic", "httpx2"):
        # O mesmo que ANTHROPIC_LOG=debug faz quando a biblioteca é importada.
        caplog.set_level(logging.DEBUG, logger=name)
    assert answer(config, haiku(config)).kind == AnswerKind.ANSWER
    [request] = network.requests
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert SECRET in request.headers["authorization"]
    assert "outra-chave" not in str(request.headers.raw) and "x-extra" not in request.headers
    assert not caplog.records


def test_a_reply_without_tokens_keeps_the_reservation(network: Network, config: Config) -> None:
    network.replies = [{**VALID, "usage": None}]
    assert answer(config, haiku(config)).kind == AnswerKind.ANSWER
    assert spent(config) > PRICE.cost(0, 8_000)


def test_the_maximum_cost_covers_the_attempts_that_are_left(network: Network, config: Config) -> None:
    def max_cost() -> Any:
        with pytest.raises(NotSaved) as needed:
            answer(config, Haiku(PaidCalls(config), config))
        return needed.value.max_cost

    both = max_cost()
    assert PRICE.cost(0, 16_000) < both < PRICE.cost(40_000, 16_000)
    network.replies = [NO_ANSWER["cut"]]
    limited = replace(config, max_model_calls=1)
    answer(limited, haiku(limited))
    assert PRICE.cost(0, 8_000) < max_cost() < both / 2
