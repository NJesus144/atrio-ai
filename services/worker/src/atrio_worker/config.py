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
    # Pergunta, data e trechos, como vão ao modelo.
    max_material_chars: int = 30_000
    max_answer_chars: int = 6_000
    max_model_calls: int = 2

    def __post_init__(self) -> None:
        if self.max_model_calls not in (1, 2):
            raise ValueError("ATRIO_MAX_MODEL_CALLS must be 1 or 2")


def load_config(env: Mapping[str, str] = os.environ) -> Config:
    environment = env.get("ATRIO_ENVIRONMENT", "")
    if environment not in ENVIRONMENTS:
        raise ValueError(f"ATRIO_ENVIRONMENT must be one of: {', '.join(sorted(ENVIRONMENTS))}")
    return Config(
        environment,
        max_chunk_chars=_positive(env, "ATRIO_MAX_CHUNK_CHARS", Config.max_chunk_chars),
        max_material_chars=_positive(env, "ATRIO_MAX_MATERIAL_CHARS", Config.max_material_chars),
        max_answer_chars=_positive(env, "ATRIO_MAX_ANSWER_CHARS", Config.max_answer_chars),
        max_model_calls=_positive(env, "ATRIO_MAX_MODEL_CALLS", Config.max_model_calls),
    )


def _positive(env: Mapping[str, str], name: str, default: int) -> int:
    value = env.get(name, str(default))
    if not value.isdecimal() or int(value) == 0:
        raise ValueError(f"{name} must be a positive integer")
    return int(value)
