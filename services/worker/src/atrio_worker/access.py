from typing import Any

from atrio_worker.contracts import Contract, load_contract

_policy = load_contract("access/policy.json")
_request = Contract("access/request.schema.json")


def can_read(request: Any) -> bool:
    if not _request.accepts(request):
        return False
    person, document, date = request["person"], request["document"], request["date"]
    rule = _policy["profiles"].get(person["profile"])
    if not person["active"] or rule is None or document["type"] not in rule["document_types"]:
        return False
    if rule["buildings"] == "all":
        return True
    return rule["buildings"] == "linked" and any(
        link["building"] == document["building"]
        and link["start"] <= date
        and (link["end"] is None or date <= link["end"])
        for link in person["links"]
    )


def has_reader(doc_type: str) -> bool:
    return any(
        rule["buildings"] in ("all", "linked") and doc_type in rule["document_types"]
        for rule in _policy["profiles"].values()
    )
