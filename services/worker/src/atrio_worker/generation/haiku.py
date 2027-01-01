"""Ligação com o Claude Haiku. Toda chamada passa por `PaidCalls`."""

import logging
import os
from dataclasses import replace
from decimal import Decimal
from time import monotonic
from typing import Any, cast

from anthropic import Anthropic, APIStatusError, DefaultHttpxClient

from atrio_worker.config import Config
from atrio_worker.generation.answer import InvalidReply, ReplyError
from atrio_worker.generation.model import ModelRequest
from atrio_worker.generation.request import retry_instructions
from atrio_worker.spending.calls import PaidCalls, PaidReply, PaidRequest, Send, ServiceReply
from atrio_worker.spending.errors import AccessRefused, StopRun
from atrio_worker.spending.keys import Key

MODEL = "claude-haiku-5-5"
ADDRESS = "https://api.anthropic.com"
EFFORT = "medium"
# 400 também chega sem crédito, e o pedido tem sempre a mesma forma: repetir nas outras perguntas só gastaria.
REFUSED_STATUS = (400, 401, 402, 403, 404)
SPEND_LIMITS = ("enforced_spend_limit_reached", "contract_spend_limit_reached")


class NotSaved(StopRun):
    """Falta uma resposta que só uma chamada paga traz."""

    def __init__(self, max_cost: Decimal) -> None:
        super().__init__("A resposta não está guardada.")
        self.max_cost = max_cost


def connect(key: Key) -> Send:
    # A biblioteca lê daqui endereço, cabeçalhos e registro, que podem desviar a chave ou mostrar o pedido.
    for name in [name for name in os.environ if name.startswith("ANTHROPIC_")]:
        del os.environ[name]
    for name in ("anthropic", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    client = Anthropic(
        api_key=key.reveal(),
        base_url=ADDRESS,
        # Cada tentativa precisa da sua reserva: a biblioteca não pode repetir.
        max_retries=0,
        open_telemetry=False,
        http_client=DefaultHttpxClient(follow_redirects=False),
    )

    def send(request: PaidRequest) -> ServiceReply:
        start = monotonic()
        try:
            message = cast(Any, client.messages.create(model=request.model, **request.body))
        except APIStatusError as error:
            if error.status_code in REFUSED_STATUS or error.error_code in SPEND_LIMITS:
                raise AccessRefused from error
            raise
        return _read(message, round(monotonic() - start, 3))

    return send


def _read(message: Any, seconds: float) -> ServiceReply:
    body = {
        "stop_reason": message.stop_reason,
        "texts": [block.text for block in message.content if block.type == "text"],
        "seconds": seconds,
    }
    usage = message.usage
    return ServiceReply(body, getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None))


class Haiku:
    """Uma instância por pergunta. Sem `send`, usa só o que está guardado."""

    def __init__(self, calls: PaidCalls, config: Config, send: Send | None = None) -> None:
        self._calls = calls
        self._config = config
        self._send = send
        self.requests: list[ModelRequest] = []
        self.replies: list[PaidReply] = []

    def reply(self, request: ModelRequest) -> str:
        self.requests.append(request)
        paid = self._paid_request(request, len(self.requests))
        if self._send:
            reply = self._calls.call(paid, self._send)
        else:
            reply = self._calls.saved(paid)
            if reply is None:
                raise NotSaved(self._max_cost(request))
        self.replies.append(reply)
        text = "".join(reply.body["texts"])
        if reply.body["stop_reason"] != "end_turn" or not text.strip():
            raise InvalidReply(ReplyError.MODEL_FAILED)
        return text

    def _paid_request(self, request: ModelRequest, attempt: int) -> PaidRequest:
        body = {
            "max_tokens": self._config.max_output_tokens,
            "system": request.instructions,
            "messages": [{"role": "user", "content": request.content}],
            "output_config": {"effort": EFFORT},
        }
        # Depois de uma falha do modelo o pedido é igual: sem o número, voltaria a mesma resposta guardada.
        return PaidRequest(MODEL, body, round=attempt)

    def _max_cost(self, request: ModelRequest) -> Decimal:
        """Desta tentativa e das que ainda podem vir, com as instruções mais longas."""
        longest = replace(request, instructions=retry_instructions(max(ReplyError, key=len)))
        attempt = len(self.requests)
        later = range(attempt + 1, self._config.max_model_calls + 1)
        requests = [
            self._paid_request(request, attempt),
            *(self._paid_request(longest, number) for number in later),
        ]
        return sum(map(self._calls.max_cost, requests), Decimal(0))
