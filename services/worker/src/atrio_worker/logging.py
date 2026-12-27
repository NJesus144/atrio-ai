import json
from typing import Any

from atrio_worker.contracts import Contract

_event = Contract("logging/event.schema.json")


def log_event(event: dict[str, Any]) -> None:
    if not _event.accepts(event):
        event = {"stage": "logging", "result": "error", "error_code": "REGISTRO_RECUSADO"}
    print(json.dumps(event), flush=True)
