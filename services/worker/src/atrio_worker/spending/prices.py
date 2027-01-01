"""Preços em dólares por milhão de tokens, conferidos em 01/01/2027."""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Budget(StrEnum):
    ANSWERS = "answers"
    JUDGE = "judge"


@dataclass(frozen=True)
class Price:
    budget: Budget
    input: Decimal
    output: Decimal = Decimal(0)
    # Acima deste tamanho o preço é outro.
    max_input_tokens: int | None = None
    # Campo do pedido que limita a saída. Sem ele, o modelo não cobra saída.
    output_limit: str | None = None

    def cost(self, input_tokens: int, output_tokens: int) -> Decimal:
        return (self.input * input_tokens + self.output * output_tokens) / 1_000_000


def dollars(value: Decimal) -> str:
    return f"US$ {value:f}".replace(".", ",")


PRICES = {
    "us.cohere.embed-v4:0": Price(Budget.ANSWERS, Decimal("0.12")),
    "claude-haiku-5-5": Price(Budget.ANSWERS, Decimal("0.10"), Decimal("0.50"), 100_000, "max_tokens"),
    "gpt-6.2-sol": Price(Budget.JUDGE, Decimal("2.00"), Decimal("10.00"), 272_000, "max_output_tokens"),
}
