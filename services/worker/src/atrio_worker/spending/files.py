import fcntl
import os
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from atrio_worker.config import REPOSITORY
from atrio_worker.spending.errors import StopRun


def outside_repository(path: Path) -> Path:
    full = Path(os.path.abspath(path.expanduser()))
    if any(place.is_relative_to(REPOSITORY) for place in (full, full.resolve())):
        raise StopRun(f"Este caminho precisa ficar fora do repositório: {full}")
    return full


def private_folder(path: Path) -> None:
    """Cria a pasta só para o dono: ela guarda perguntas e trechos."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.mkdir(mode=0o700, exist_ok=True)
    except OSError as error:
        raise _cannot_write(path, error) from None


@contextmanager
def locked(path: Path) -> Generator[None]:
    """Uma execução por vez. A trava some sozinha se o processo morrer."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.with_suffix(".lock").open("w")
    except OSError as error:
        raise _cannot_write(path, error) from None
    with lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def write_file(path: Path, text: str) -> None:
    """Troca o arquivo de uma vez e só volta com ele no disco."""
    temporary = path.with_suffix(f".{uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
        folder = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(folder)
        finally:
            os.close(folder)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        raise _cannot_write(path, error) from None


def _cannot_write(path: Path, error: OSError) -> StopRun:
    return StopRun(f"Não foi possível gravar em {path}: {error.strerror}")
