import re

from atrio_worker.contracts import load_contract

_patterns = load_contract("privacy/patterns.json")
_kept = "|".join(kept["pattern"] for kept in _patterns["kept"])


def _compile(rule: dict[str, str]) -> re.Pattern[str]:
    kept = f"({_kept})|" if rule.get("skip_kept") else "()"
    return re.compile(kept + rule["pattern"])


_rules = [(_compile(rule), rule["marker"]) for rule in _patterns["masked"]]


def mask_personal_data(text: str) -> str:
    for expression, marker in _rules:
        text = expression.sub(lambda match, marker=marker: match[1] or marker, text)
    return text
