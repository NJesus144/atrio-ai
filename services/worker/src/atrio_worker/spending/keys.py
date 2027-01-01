import os
import stat
from enum import StrEnum
from pathlib import Path

from atrio_worker.spending.errors import StopRun
from atrio_worker.spending.files import outside_repository


class KeyName(StrEnum):
    ANTHROPIC = "ANTHROPIC_API_KEY"
    OPENAI = "OPENAI_API_KEY"


class Key:
    """Só `reveal` mostra o valor."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Key(***)"


def read_key(path: Path, name: KeyName) -> Key:
    path = outside_repository(path)
    try:
        # Sem bloquear, caso o caminho seja um pipe.
        with open(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb") as file:
            status = os.fstat(file.fileno())
            if not stat.S_ISREG(status.st_mode):
                raise StopRun(f"O caminho das chaves não é um arquivo: {path}")
            if status.st_uid != os.getuid() or status.st_mode & 0o077:
                raise StopRun(f"Outro usuário pode acessar o arquivo de chaves. Rode: chmod 600 {path}")
            text = file.read().decode("utf-8-sig", errors="replace")
    except OSError as error:
        raise StopRun(f"O arquivo de chaves não pode ser lido: {path}: {error.strerror}") from None
    for line in text.splitlines():
        found, _, value = line.partition("=")
        value = value.strip().strip("\"'")
        if found.strip() == name and value:
            return Key(value)
    raise StopRun(f"O arquivo de chaves não tem {name}: {path}")
