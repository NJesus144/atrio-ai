"""O modelo de IA, atrás de uma interface."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ModelRequest:
    instructions: str
    # JSON com a pergunta, a data e os trechos: nada daqui é instrução.
    content: str
    max_reply_chars: int


class Model(Protocol):
    def reply(self, request: ModelRequest) -> str:
        """Faz uma única chamada, sem repetir por conta própria: o limite é de quem chama."""
        ...


class SimulatedModel:
    """Responde com uma função do teste, sem rede e sem custo."""

    def __init__(self, respond: Callable[[ModelRequest], str]) -> None:
        self._respond = respond
        self.requests: list[ModelRequest] = []

    def reply(self, request: ModelRequest) -> str:
        self.requests.append(request)
        return self._respond(request)
