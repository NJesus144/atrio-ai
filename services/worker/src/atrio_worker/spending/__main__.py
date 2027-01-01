"""Mostra o gasto de cada teto e quanto falta, sem chave e sem rede."""

import os
import sys
from collections.abc import Mapping
from decimal import ROUND_UP, Decimal

from atrio_worker.config import load_config
from atrio_worker.spending.calls import PaidCalls
from atrio_worker.spending.errors import StopRun
from atrio_worker.spending.prices import Budget, dollars

LABELS = {Budget.ANSWERS: "Respostas e vetores", Budget.JUDGE: "Avaliadora"}


def main(env: Mapping[str, str] = os.environ) -> int:
    try:
        calls = PaidCalls(load_config(env))
        for budget, label in LABELS.items():
            ceiling = calls.ceiling(budget)
            spent = calls.spent(budget).quantize(Decimal("0.0001"), ROUND_UP)
            left = max(ceiling - spent, Decimal(0))
            print(f"{label}: gasto {dollars(spent)} de {dollars(ceiling)}; faltam {dollars(left)}")
    except StopRun as stop:
        print(stop, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
