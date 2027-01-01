import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx2
import pytest

from atrio_worker.config import Config
from atrio_worker.evaluation.judge import INSTRUCTIONS, SCHEMA, Judge, check_verdict, connect
from atrio_worker.spending.calls import PaidCalls
from atrio_worker.spending.errors import AccessRefused, ServiceFailed
from atrio_worker.spending.keys import Key
from atrio_worker.spending.prices import PRICES, Budget

SECRET = "chave-falsa-do-teste"  # noqa: S105
PRICE = PRICES["gpt-6.2-sol"]
CONTENT = "conteudo-que-nao-pode-vazar"


def verdict(cited: int = 1, claimed: int = 1, grade: str = "correta", **changes: Any) -> str:
    data = {
        "grade": grade,
        "reason": "Motivo.",
        "citations": [{"citation": n, "supports": True} for n in range(1, cited + 1)],
        "claims": [{"claim": n, "facts": 2, "supported_facts": 2} for n in range(1, claimed + 1)],
        "old_rule_as_current": False,
    }
    return json.dumps({**data, **changes})


def response(text: str, status: str = "completed") -> dict[str, Any]:
    output: dict[str, Any] = {
        "type": "message",
        "id": "msg_1",
        "role": "assistant",
        "status": status,
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }
    return {
        "id": "resp_1",
        "object": "response",
        "created_at": 0,
        "model": "gpt-6.2-sol",
        "status": status,
        "output": [{"type": "reasoning", "id": "rs_1", "summary": []}, output],
        "usage": {
            "input_tokens": 1_000,
            "output_tokens": 300,
            "total_tokens": 1_300,
            "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
            "output_tokens_details": {"reasoning_tokens": 200},
        },
    }


class Network:
    """Fica no lugar da rede, abaixo da biblioteca. Repete a última resposta."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.status = 200
        self.replies: list[Any] = [response(verdict())]

    def send(self, request: httpx2.Request) -> httpx2.Response:
        request.read()
        self.requests.append(request)
        body = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return httpx2.Response(self.status, json=body)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # Registra cada nome no monkeypatch, para `connect` não mudar o ambiente dos outros testes.
    for name in [name for name in os.environ if name.startswith("OPENAI_")]:
        monkeypatch.delenv(name)


@pytest.fixture
def network(monkeypatch: pytest.MonkeyPatch) -> Network:
    network = Network()

    def send(_: httpx2.HTTPTransport, request: httpx2.Request) -> httpx2.Response:
        return network.send(request)

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", send)
    return network


@pytest.fixture
def calls(tmp_path: Path) -> PaidCalls:
    return PaidCalls(Config("local", data_folder=tmp_path / "data"), paid=True)


def judge(calls: PaidCalls) -> Judge:
    return Judge(calls, connect(Key(SECRET)))


def test_the_request_goes_to_the_fixed_address_and_keeps_nothing_there(
    calls: PaidCalls, network: Network, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("OPENAI_BASE_URL", "OPENAI_CUSTOM_HEADERS", "OPENAI_ORG_ID", "OPENAI_PROJECT_ID"):
        monkeypatch.setenv(name, "X-Desvio: https://example.com")
    assert judge(calls).judge(CONTENT, 1, 1).verdict

    [request] = network.requests
    assert str(request.url) == "https://api.openai.com/v1/responses"
    assert request.headers["authorization"] == f"Bearer {SECRET}"
    assert not {"x-desvio", "openai-organization", "openai-project"} & set(request.headers)
    body = json.loads(request.content)
    assert body["model"] == "gpt-6.2-sol"
    assert body["store"] is False
    assert body["max_output_tokens"] > 0
    assert body["instructions"] == INSTRUCTIONS
    assert body["input"] == [{"role": "user", "content": CONTENT}]
    assert body["text"]["format"] == {
        "type": "json_schema",
        "name": "verdict",
        "strict": True,
        "schema": SCHEMA,
    }
    assert body["prompt_cache_options"] == {"mode": "explicit"}
    assert body["service_tier"] == "default"


def test_the_cost_comes_from_the_usage_of_the_service(calls: PaidCalls, network: Network) -> None:
    assert judge(calls).judge(CONTENT, 1, 1).cost == PRICE.cost(1_000, 300)
    assert calls.spent(Budget.JUDGE) == PRICE.cost(1_000, 300)
    assert calls.spent(Budget.ANSWERS) == 0


@pytest.mark.parametrize(
    "first",
    [
        response("sem formato"),
        response(verdict(), status="incomplete"),
        response(verdict(cited=0)),
        response(verdict(claimed=2)),
    ],
)
def test_an_invalid_verdict_gets_one_more_attempt(calls: PaidCalls, network: Network, first: Any) -> None:
    network.replies = [first, response(verdict())]
    assert judge(calls).judge(CONTENT, 1, 1).verdict
    assert len(network.requests) == 2


def test_two_invalid_verdicts_leave_no_grade_and_are_not_paid_again(
    calls: PaidCalls, network: Network
) -> None:
    network.replies = [response("sem formato")]
    for _ in range(2):
        assert judge(calls).judge(CONTENT, 1, 1).verdict is None
    assert len(network.requests) == 2


@pytest.mark.parametrize(
    "changes",
    [
        {"citations": [{"citation": 1, "supports": True}] * 2},
        {"claims": [{"claim": 1, "facts": 1, "supported_facts": 2}]},
        {"grade": "ótima"},
        {"reason": " "},
        {"extra": 1},
    ],
)
def test_the_code_checks_the_verdict(changes: dict[str, Any]) -> None:
    assert check_verdict(verdict(), 1, 1)
    assert check_verdict(verdict(**changes), 1, 1) is None


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, {}),
        (403, {}),
        (404, {"code": "model_not_found"}),
        (429, {"code": "insufficient_quota", "type": "insufficient_quota"}),
    ],
)
def test_no_access_or_credit_stops_the_run(
    calls: PaidCalls,
    network: Network,
    caplog: pytest.LogCaptureFixture,
    status: int,
    error: dict[str, str],
) -> None:
    caplog.set_level(logging.DEBUG)
    network.status = status
    network.replies = [{"error": {"message": f"{SECRET} {CONTENT}", **error}}]
    with pytest.raises(AccessRefused) as raised:
        judge(calls).judge(CONTENT, 1, 1)
    assert len(network.requests) == 1
    assert str(status) in str(raised.value)
    for text in (str(raised.value), caplog.text):
        assert SECRET not in text and CONTENT not in text


@pytest.mark.parametrize("status", [429, 500, 503])
def test_a_service_failure_is_not_repeated_nor_spends_the_second_attempt(
    calls: PaidCalls, network: Network, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    caplog.set_level(logging.DEBUG)
    network.status = status
    network.replies = [{"error": {"message": f"{SECRET} {CONTENT}", "code": "rate_limit_exceeded"}}]
    with pytest.raises(ServiceFailed) as raised:
        judge(calls).judge(CONTENT, 1, 1)
    assert len(network.requests) == 1
    assert SECRET not in str(raised.value) + caplog.text
    assert CONTENT not in str(raised.value) + caplog.text


def test_a_failed_response_is_a_service_failure(calls: PaidCalls, network: Network) -> None:
    network.replies = [response("", status="failed")]
    with pytest.raises(ServiceFailed):
        judge(calls).judge(CONTENT, 1, 1)
    assert len(network.requests) == 1
