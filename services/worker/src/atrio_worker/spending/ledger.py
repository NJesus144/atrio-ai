"""O registro de gastos, somado entre todas as execuções."""

import json
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

from atrio_worker.spending.errors import StopRun
from atrio_worker.spending.files import locked, write_file
from atrio_worker.spending.prices import Budget, dollars


@dataclass(frozen=True)
class _Call:
    id: str
    model: str
    budget: Budget
    # A reserva, até o serviço informar os tokens.
    cost: Decimal


class Ledger:
    def __init__(self, folder: Path) -> None:
        self._path = folder / "spending.json"

    def spent(self, budget: Budget) -> Decimal:
        return _total(self._read(), budget)

    def reserve(self, budget: Budget, model: str, cost: Decimal, ceiling: Decimal) -> str:
        with locked(self._path):
            calls = self._read()
            spent = _total(calls, budget)
            if spent + cost > ceiling:
                raise StopRun(
                    f"Teto de gasto: a chamada a {model} pode custar {dollars(cost)}, e já foram gastos "
                    f"{dollars(spent)} de {dollars(ceiling)}. Ela não foi feita."
                )
            call = _Call(str(uuid4()), model, budget, cost)
            self._write([*calls, call])
        return call.id

    def settle(self, call_id: str, cost: Decimal) -> None:
        with locked(self._path):
            calls = self._read()
            if all(call.id != call_id for call in calls):
                raise StopRun(f"O registro de gastos perdeu uma chamada em andamento: {self._path}")
            self._write([replace(call, cost=cost) if call.id == call_id else call for call in calls])

    def _read(self) -> list[_Call]:
        try:
            return _parse(json.loads(self._path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return []
        except (OSError, ValueError, TypeError, LookupError, ArithmeticError, RecursionError):
            raise StopRun(
                f"O registro de gastos não pode ser lido: {self._path}. Nenhum serviço será chamado."
            ) from None

    def _write(self, calls: list[_Call]) -> None:
        items = [
            {"id": call.id, "model": call.model, "budget": call.budget, "cost": str(call.cost)}
            for call in calls
        ]
        write_file(self._path, json.dumps({"calls": items}, indent=1))


def _total(calls: list[_Call], budget: Budget) -> Decimal:
    return sum((call.cost for call in calls if call.budget == budget), Decimal(0))


def _parse(data: Any) -> list[_Call]:
    items: Any = data["calls"]
    if not isinstance(items, list):
        raise TypeError
    return [_call(item) for item in items]  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]


def _call(item: Any) -> _Call:
    call_id, model = item["id"], item["model"]
    if not isinstance(call_id, str) or not isinstance(model, str):
        raise TypeError
    return _Call(call_id, model, Budget(item["budget"]), parse_cost(item["cost"]))


def parse_cost(value: Any) -> Decimal:
    if not isinstance(value, str):
        raise TypeError
    cost = Decimal(value)
    if not cost.is_finite() or cost < 0:
        raise ValueError
    return cost
