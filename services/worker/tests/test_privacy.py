import json
from time import process_time

import pytest

from atrio_worker.config import REPOSITORY_CONTRACTS
from atrio_worker.contracts import load_contract
from atrio_worker.privacy import mask_personal_data

CASES = load_contract("privacy/cases.json")
STRESS = load_contract("privacy/stress.json")
GOLDEN = sorted((REPOSITORY_CONTRACTS.parent / "eval" / "golden").glob("*.json"))
SOURCES = sorted((REPOSITORY_CONTRACTS.parent / "corpus" / "predios").glob("*/fontes/*.md"))


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_cases(case: dict[str, str]) -> None:
    masked = mask_personal_data(case["text"])
    assert masked == case["masked"]
    assert mask_personal_data(masked) == masked


def test_evidence_of_the_60_questions_does_not_change() -> None:
    questions = [
        question for path in GOLDEN for question in json.loads(path.read_text(encoding="utf-8"))["questions"]
    ]
    quotes = [
        alternative["quote"]
        for question in questions
        for group in question["evidence_groups"]
        for alternative in group["alternatives"]
    ]
    assert len(questions) == 60
    assert quotes
    assert [mask_personal_data(quote) for quote in quotes] == quotes


def test_corpus_changes_only_where_there_is_personal_data() -> None:
    lines = [line for path in SOURCES for line in path.read_text(encoding="utf-8").splitlines()]
    changed = [line for line in lines if mask_personal_data(line) != line]
    assert changed
    assert changed == [line for line in lines if "CPF " in line]


@pytest.mark.parametrize("unit", STRESS, ids=range(len(STRESS)))
def test_long_text_is_masked_in_less_than_a_second(unit: str) -> None:
    text = (unit * 100_000)[:100_000]
    start = process_time()
    mask_personal_data(text)
    assert process_time() - start < 1
