import re
from collections.abc import Sequence

from atrio_worker.contracts import load_contract

# Começo, fim e marca de um dado pessoal no texto.
type Span = tuple[int, int, str]

_patterns = load_contract("privacy/patterns.json")
MARKERS: dict[str, str] = {rule["name"]: rule["marker"] for rule in _patterns["masked"]}
_kept = "|".join(kept["pattern"] for kept in _patterns["kept"])


def _compile(rule: dict[str, str]) -> re.Pattern[str]:
    kept = f"({_kept})|" if rule.get("skip_kept") else "()"
    return re.compile(kept + rule["pattern"])


_rules = [(_compile(rule), rule["marker"]) for rule in _patterns["masked"]]


def find_personal_data(text: str) -> list[Span]:
    found: list[Span] = []
    for expression, marker in _rules:
        spans = [(*match.span(), marker) for match in expression.finditer(text) if not match[1]]
        found += spans
        text = blank(text, spans)
    return sorted(found)


def blank(text: str, spans: Sequence[Span]) -> str:
    """Troca cada dado por uma marca neutra do mesmo tamanho, para as posições não mudarem."""
    return _substitute(text, [(start, end, f"[{chr(0) * (end - start - 2)}]") for start, end, _ in spans])


def mask_personal_data(text: str) -> str:
    return _substitute(text, find_personal_data(text))


def _substitute(text: str, spans: Sequence[Span]) -> str:
    parts: list[str] = []
    position = 0
    for start, end, replacement in spans:
        parts += [text[position:start], replacement]
        position = end
    return "".join([*parts, text[position:]])
