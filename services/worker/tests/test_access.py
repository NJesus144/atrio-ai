from pathlib import Path
from typing import Any

import pytest
import yaml

from atrio_worker.access import can_read
from atrio_worker.config import REPOSITORY_CONTRACTS
from atrio_worker.contracts import load_contract

CASES = load_contract("access/cases.json")
PROFILES = list(load_contract("access/policy.json")["profiles"])
FACT_SHEETS = sorted((REPOSITORY_CONTRACTS.parent / "corpus" / "predios").glob("*/ficha.yaml"))


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
def test_shared_cases(case: dict[str, Any]) -> None:
    assert can_read(case["request"]) is case["allowed"]


def test_all_buildings_are_checked() -> None:
    assert len(FACT_SHEETS) == 5


@pytest.mark.parametrize("path", FACT_SHEETS, ids=lambda path: path.parent.name)
def test_policy_matches_the_corpus(path: Path) -> None:
    sheet = yaml.safe_load(path.read_text(encoding="utf-8"))
    building = sheet["predio"]["codigo"]
    for document in sheet["documentos"]:
        readers = {
            profile
            for profile in PROFILES
            if can_read(
                {
                    "person": {
                        "profile": profile,
                        "active": True,
                        "links": [{"building": building, "start": "2020-01-01", "end": None}],
                    },
                    "document": {"type": document["tipo"], "building": building},
                    "date": "2026-12-27",
                }
            )
        }
        assert readers == set(document["perfis"]), document["id"]
