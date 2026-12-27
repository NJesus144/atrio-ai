from typing import Any

import pytest

from atrio_worker.contracts import load_contract, question_message, question_request

CASES = load_contract("questions/cases.json")
CONTRACTS = {"request": question_request, "message": question_message}


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_cases(case: dict[str, Any]) -> None:
    assert CONTRACTS[case["schema"]].accepts(case["value"]) is case["valid"]
