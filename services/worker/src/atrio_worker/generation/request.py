"""Monta o pedido ao modelo, com os trechos separados das instruções."""

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

from atrio_worker.retrieval.material import Notice, Passage

INSTRUCTIONS = Path(__file__).with_name("instructions.md").read_text(encoding="utf-8")


def retry_instructions(error_code: str) -> str:
    """Leva só o código do erro: a resposta recusada pode repetir uma ordem de um documento."""
    return f"{INSTRUCTIONS}\n## Nova tentativa\n\nSua resposta anterior foi recusada: `{error_code}`.\n"


def select_passages(
    question: str, today: date, material: Sequence[Passage], max_chars: int
) -> tuple[Passage, ...]:
    """Escolhe os trechos que cabem no limite. O número de cada um é a sua posição, a partir de 1."""
    by_id = {passage.id: passage for passage in material}
    selected: list[Passage] = []
    for passage in material:
        if passage.attached:
            continue
        # Sem o trecho que o acompanha, o texto perderia a regra atual ou a origem da dúvida.
        group = [item for item in _with_sources(passage, by_id) if item not in selected]
        if len(write_content(question, today, [*selected, *group])) <= max_chars:
            selected += group
    return tuple(selected)


def write_content(question: str, today: date, passages: Sequence[Passage]) -> str:
    numbers = {passage.id: number for number, passage in enumerate(passages, start=1)}
    content = {
        "question": question,
        "date": today.isoformat(),
        "passages": [
            {
                "number": numbers[passage.id],
                "building": passage.key.building,
                "title": passage.title,
                "section": passage.section,
                "pages": passage.pages,
                "text": passage.text,
                "notices": [_notice(notice, numbers) for notice in passage.notices],
            }
            for passage in passages
        ],
    }
    return json.dumps(content, ensure_ascii=False)


def _with_sources(passage: Passage, by_id: dict[str, Passage]) -> list[Passage]:
    group = [passage]
    for item in group:
        sources = [by_id[notice.source] for notice in item.notices if notice.source in by_id]
        group += [source for source in dict.fromkeys(sources) if source not in group]
    return group


def _notice(notice: Notice, numbers: dict[str, int]) -> dict[str, Any]:
    fields = {
        "kind": notice.kind,
        "text": notice.text,
        "start": notice.start.isoformat() if notice.start else None,
        "end": notice.end.isoformat() if notice.end else None,
        "passage": numbers.get(notice.source or ""),
    }
    return {name: value for name, value in fields.items() if value is not None}
