import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

ENVIRONMENTS = {"local", "dev", "prod"}
REPOSITORY_CONTRACTS = Path(__file__).resolve().parents[4] / "contracts"


@dataclass(frozen=True)
class Config:
    environment: str
    max_chunk_chars: int = 2000


def load_config(env: Mapping[str, str] = os.environ) -> Config:
    environment = env.get("ATRIO_ENVIRONMENT", "")
    if environment not in ENVIRONMENTS:
        raise ValueError(f"ATRIO_ENVIRONMENT must be one of: {', '.join(sorted(ENVIRONMENTS))}")
    limit = env.get("ATRIO_MAX_CHUNK_CHARS", str(Config.max_chunk_chars))
    if not limit.isdecimal() or int(limit) == 0:
        raise ValueError("ATRIO_MAX_CHUNK_CHARS must be a positive integer")
    return Config(environment, int(limit))
