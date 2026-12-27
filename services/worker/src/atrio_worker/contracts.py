import json
from typing import Any

from jsonschema import Draft202012Validator

from atrio_worker.config import REPOSITORY_CONTRACTS


def load_contract(name: str) -> Any:
    return json.loads((REPOSITORY_CONTRACTS / name).read_text(encoding="utf-8"))


class Contract:
    def __init__(self, name: str) -> None:
        schema = load_contract(name)
        Draft202012Validator.check_schema(schema)
        self._validator = Draft202012Validator(schema)

    def accepts(self, value: Any) -> bool:
        return self._validator.is_valid(value)  # pyright: ignore[reportUnknownMemberType]


question_request = Contract("questions/request.schema.json")
question_message = Contract("questions/message.schema.json")
