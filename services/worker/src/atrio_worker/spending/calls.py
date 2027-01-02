"""O único caminho das chamadas pagas: confere o teto antes, anota o gasto e guarda a resposta."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from atrio_worker.config import Config
from atrio_worker.spending.errors import AccessRefused, ServiceFailed, StopRun
from atrio_worker.spending.files import locked, outside_repository, private_folder, write_file
from atrio_worker.spending.keys import Key, KeyName, read_key
from atrio_worker.spending.ledger import Ledger, parse_cost
from atrio_worker.spending.prices import PRICES, Budget, Price

PAID_OPTION = "--paid"
# Folga para o que o serviço acrescenta ao pedido, como marcações e instruções de formato.
EXTRA_INPUT_TOKENS = 2_000


@dataclass(frozen=True)
class PaidRequest:
    model: str
    # Todos os parâmetros enviados, menos o modelo. O máximo de saída é lido daqui.
    body: dict[str, Any]
    round: int = 1


@dataclass(frozen=True)
class ServiceReply:
    # Precisa caber em JSON.
    body: Any
    input_tokens: int | None
    output_tokens: int | None = None


@dataclass(frozen=True)
class PaidReply(ServiceReply):
    # O que contou no teto quando a chamada foi feita. Usar a resposta guardada não custa de novo.
    cost: Decimal = Decimal(0)


Send = Callable[[PaidRequest], ServiceReply]


class PaidCalls:
    def __init__(self, config: Config, paid: bool = False) -> None:
        if config.environment != "local":
            raise StopRun("Os serviços pagos só funcionam com ATRIO_ENVIRONMENT=local.")
        self._config = config
        self._paid = paid
        self._folder = outside_repository(config.data_folder)
        self._ledger = Ledger(self._folder)

    def call(self, request: PaidRequest, send: Send) -> PaidReply:
        """`send` faz uma só tentativa, sem repetição da biblioteca, e lança `AccessRefused` sem acesso."""
        reserved = self.max_cost(request)
        saved = self.saved(request)
        if saved:
            return saved
        self._require_paid()
        path = self._reply_path(request)
        private_folder(self._folder)
        with locked(path):
            # Outra execução pode ter feito o mesmo pedido durante a espera.
            return _read_reply(path) or self._pay(request, send, reserved, path)

    def max_cost(self, request: PaidRequest) -> Decimal:
        price = _price(request.model)
        input_tokens = len(_serialize(request.body).encode()) + EXTRA_INPUT_TOKENS
        if price.max_input_tokens is not None and input_tokens > price.max_input_tokens:
            raise StopRun(
                f"O pedido a {request.model} pode passar de {price.max_input_tokens} tokens de entrada."
            )
        if price.output_limit is None:
            return price.cost(input_tokens, 0)
        output_tokens = _count(request.body.get(price.output_limit))
        if not output_tokens:
            raise StopRun(f"O pedido a {request.model} não tem o máximo de saída em {price.output_limit}.")
        return price.cost(input_tokens, output_tokens)

    def saved(self, request: PaidRequest) -> PaidReply | None:
        return _read_reply(self._reply_path(request))

    def key(self, name: KeyName) -> Key:
        self._require_paid()
        return read_key(self._config.keys_file, name)

    def spent(self, budget: Budget) -> Decimal:
        return self._ledger.spent(budget)

    def ceiling(self, budget: Budget) -> Decimal:
        return self._config.judge_ceiling if budget == Budget.JUDGE else self._config.answers_ceiling

    def _pay(self, request: PaidRequest, send: Send, reserved: Decimal, path: Path) -> PaidReply:
        price = _price(request.model)
        call_id = self._ledger.reserve(price.budget, request.model, reserved, self.ceiling(price.budget))
        reply = _send(request, send)
        if isinstance(reply, Exception):
            raise reply
        input_tokens, output_tokens = _count(reply.input_tokens), _count(reply.output_tokens)
        informed = input_tokens and (price.output_limit is None or output_tokens is not None)
        cost = price.cost(input_tokens or 0, output_tokens or 0) if informed else reserved
        text = json.dumps(
            {
                "body": reply.body,
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost": str(cost),
            }
        )
        # Antes do acerto: se parar entre os dois, vale a reserva.
        write_file(path, text)
        if informed:
            self._ledger.settle(call_id, cost)
        return PaidReply(json.loads(text)["body"], input_tokens, output_tokens, cost)

    def _require_paid(self) -> None:
        if not self._paid:
            raise StopRun(
                f"A execução não foi marcada como paga. Para chamar os serviços, use {PAID_OPTION}."
            )

    def _reply_path(self, request: PaidRequest) -> Path:
        identity = _serialize({"model": request.model, "body": request.body, "round": request.round})
        return self._folder / "replies" / f"{hashlib.sha256(identity.encode()).hexdigest()}.json"


def _send(request: PaidRequest, send: Send) -> ServiceReply | Exception:
    """Devolve o erro em vez de lançar: assim o original, que pode trazer a chave, não vai junto."""
    try:
        return send(request)
    except Exception as error:
        # `AccessRefused` traz o erro da biblioteca como causa.
        status = getattr(error.__cause__ if isinstance(error, AccessRefused) else error, "status_code", None)
        code = f", código {status}" if isinstance(status, int) else ""
        if isinstance(error, AccessRefused) or status in (401, 403):
            return AccessRefused(
                f"O serviço recusou a chave, o crédito ou o acesso ao modelo {request.model}{code}."
            )
        return ServiceFailed(f"A chamada a {request.model} falhou: {type(error).__name__}{code}.")


def _read_reply(path: Path) -> PaidReply | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return PaidReply(data["body"], data["input_tokens"], data["output_tokens"], parse_cost(data["cost"]))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, LookupError, ArithmeticError, RecursionError):
        raise StopRun(f"A resposta guardada não pode ser lida: {path}. Nada foi cobrado de novo.") from None


def _price(model: str) -> Price:
    if model not in PRICES:
        raise StopRun(f"O modelo {model} não tem preço cadastrado. Nenhum serviço foi chamado.")
    return PRICES[model]


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _serialize(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
