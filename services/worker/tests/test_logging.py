import json
from typing import Any

import pytest

from atrio_worker.contracts import load_contract
from atrio_worker.logging import log_event

CASES = load_contract("logging/cases.json")


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_cases(case: dict[str, Any], capsys: pytest.CaptureFixture[str]) -> None:
    log_event(case["value"])
    written = json.loads(capsys.readouterr().out)
    refused = {"stage": "logging", "result": "error", "error_code": "REGISTRO_RECUSADO"}
    assert written == (case["value"] if case["valid"] else refused)
