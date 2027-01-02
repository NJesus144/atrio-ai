"""Ligação com a avaliadora e conferência do que ela devolve. Toda chamada passa por `PaidCalls`."""

import json
import logging
import os
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from time import monotonic
from typing import Any, cast

from jsonschema import Draft202012Validator
from openai import APIStatusError, DefaultHttpxClient, OpenAI

from atrio_worker.spending.calls import PaidCalls, PaidReply, PaidRequest, Send, ServiceReply
from atrio_worker.spending.errors import AccessRefused, NotSaved
from atrio_worker.spending.keys import Key

MODEL = "gpt-6.2-sol"
ADDRESS = "https://api.openai.com/v1"
EFFORT = "medium"
# O raciocínio do modelo conta aqui.
MAX_OUTPUT_TOKENS = 4_000
ATTEMPTS = 2
GRADES = ("correta", "incompleta", "errada")
INSTRUCTIONS = Path(__file__).with_name("judge_instructions.md").read_text(encoding="utf-8")
RETRY = (
    "\n## Nova tentativa\n\nSua resposta anterior foi recusada: siga o formato e avalie cada citação "
    "e cada afirmação, uma única vez.\n"
)
# Com o mesmo formato em toda chamada, 400 se repetiria nas outras perguntas.
REFUSED_STATUS = (400, 401, 402, 403, 404)
NO_CREDIT = ("insufficient_quota", "billing_hard_limit_reached")


def _object(**properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": [*properties],
        "properties": properties,
    }


_NUMBER = {"type": "integer", "minimum": 0}
_BOOLEAN = {"type": "boolean"}
SCHEMA = _object(
    grade={"type": "string", "enum": [*GRADES]},
    reason={"type": "string"},
    citations={"type": "array", "items": _object(citation=_NUMBER, supports=_BOOLEAN)},
    claims={"type": "array", "items": _object(claim=_NUMBER, facts=_NUMBER, supported_facts=_NUMBER)},
    old_rule_as_current=_BOOLEAN,
)
_validator = Draft202012Validator(SCHEMA)


@dataclass(frozen=True)
class Verdict:
    grade: str
    reason: str
    # Na ordem das citações da resposta.
    supports: tuple[bool, ...]
    facts: int
    supported_facts: int
    old_rule: bool

    @property
    def correct(self) -> bool:
        return self.grade == GRADES[0]


@dataclass(frozen=True)
class Judgement:
    # None: as duas tentativas vieram em formato inválido.
    verdict: Verdict | None
    cost: Decimal
    seconds: float


def connect(key: Key) -> Send:
    # A biblioteca lê daqui endereço, cabeçalhos e registro, que podem desviar a chave ou mostrar o pedido.
    for name in [name for name in os.environ if name.startswith("OPENAI_")]:
        del os.environ[name]
    for name in ("openai", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    client = OpenAI(
        api_key=key.reveal(),
        base_url=ADDRESS,
        # Cada tentativa precisa da sua reserva: a biblioteca não pode repetir.
        max_retries=0,
        http_client=DefaultHttpxClient(follow_redirects=False),
    )

    def send(request: PaidRequest) -> ServiceReply:
        start = monotonic()
        try:
            response = cast(Any, client.responses.create(model=request.model, **request.body))
        except APIStatusError as error:
            if error.status_code in REFUSED_STATUS or {error.code, error.type} & set(NO_CREDIT):
                raise AccessRefused from error
            raise
        if response.status == "failed":
            raise RuntimeError
        return _read(response, round(monotonic() - start, 3))

    return send


def _read(response: Any, seconds: float) -> ServiceReply:
    body = {"status": response.status, "text": response.output_text, "seconds": seconds}
    usage = response.usage
    return ServiceReply(body, getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None))


class Judge:
    """Sem `send`, usa só o que está guardado."""

    def __init__(self, calls: PaidCalls, send: Send | None = None) -> None:
        self._calls = calls
        self._send = send

    def judge(self, content: str, citations: int, claims: int) -> Judgement:
        replies: list[PaidReply] = []
        verdict = None
        for attempt in range(1, ATTEMPTS + 1):
            request = _request(content, attempt)
            if self._send:
                reply = self._calls.call(request, self._send)
            else:
                reply = self._calls.saved(request)
                if reply is None:
                    later = (_request(content, number) for number in range(attempt, ATTEMPTS + 1))
                    raise NotSaved(sum(map(self._calls.max_cost, later), Decimal(0)))
            replies.append(reply)
            if reply.body["status"] == "completed":
                verdict = check_verdict(reply.body["text"], citations, claims)
            if verdict:
                break
        return Judgement(
            verdict,
            sum((reply.cost for reply in replies), Decimal(0)),
            sum(reply.body["seconds"] for reply in replies),
        )


def check_verdict(text: str, citations: int, claims: int) -> Verdict | None:
    """None se o formato não vale ou se falta ou sobra citação ou afirmação."""
    try:
        data: Any = json.loads(text)
        if not _validator.is_valid(data):  # pyright: ignore[reportUnknownMemberType]
            return None
    except (ValueError, RecursionError):
        return None
    cited = sorted(data["citations"], key=lambda item: item["citation"])
    claimed = sorted(data["claims"], key=lambda item: item["claim"])
    if (
        [item["citation"] for item in cited] != list(range(1, citations + 1))
        or [item["claim"] for item in claimed] != list(range(1, claims + 1))
        or any(item["supported_facts"] > item["facts"] for item in claimed)
        or not data["reason"].strip()
    ):
        return None
    return Verdict(
        data["grade"],
        data["reason"],
        tuple(item["supports"] for item in cited),
        sum(int(item["facts"]) for item in claimed),
        sum(int(item["supported_facts"]) for item in claimed),
        data["old_rule_as_current"],
    )


def _request(content: str, attempt: int) -> PaidRequest:
    body: dict[str, Any] = {
        "instructions": INSTRUCTIONS if attempt == 1 else INSTRUCTIONS + RETRY,
        "input": [{"role": "user", "content": content}],
        "text": {"format": {"type": "json_schema", "name": "verdict", "strict": True, "schema": SCHEMA}},
        "reasoning": {"effort": EFFORT},
        "max_output_tokens": MAX_OUTPUT_TOKENS,
        "store": False,
        # Gravar no cache custa mais que o preço cadastrado, e outro nível de serviço também.
        "prompt_cache_options": {"mode": "explicit"},
        "service_tier": "default",
    }
    return PaidRequest(MODEL, body, round=attempt)
