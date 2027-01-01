from decimal import Decimal


class StopRun(Exception):
    """Interrompe a execução inteira: não é falha do modelo e não pode virar nova tentativa."""


class AccessRefused(StopRun):
    """O serviço recusou a chave, o crédito ou o acesso."""


class NotSaved(StopRun):
    """Falta uma resposta que só uma chamada paga traz."""

    def __init__(self, max_cost: Decimal) -> None:
        super().__init__("A resposta não está guardada.")
        self.max_cost = max_cost


class ServiceFailed(Exception):
    """O serviço falhou nesta chamada. Não traz a mensagem original, que pode conter a chave."""
