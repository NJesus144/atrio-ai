"""A nota de cada pergunta respondida: da avaliadora ou, sem ela, só do código."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any

from atrio_worker.evaluation.judge import Judge, Verdict
from atrio_worker.evaluation.run import Case
from atrio_worker.generation.answer import MESSAGES, AnswerKind
from atrio_worker.privacy import mask_personal_data
from atrio_worker.spending.errors import NotSaved, StopRun

Record = dict[str, Any]
# O começo da resposta esperada diz qual texto fixo é a saída certa.
FIXED_STARTS = ("Não encontrei", "Não consigo confirmar", "Por enquanto")


class Status(StrEnum):
    JUDGED = "avaliadora"
    CODE = "código"
    UNSCORED = "formato inválido nas duas tentativas"
    PENDING = "falta a avaliadora"
    UNANSWERED = "sem resposta guardada"


@dataclass(frozen=True)
class Grade:
    case: Case
    record: Record | None
    status: Status
    # None sem nota.
    correct: bool | None = None
    verdict: Verdict | None = None
    cost: Decimal = Decimal(0)
    seconds: float = 0

    @property
    def id(self) -> str:
        return self.case.item["id"]

    @property
    def wants_answer(self) -> bool:
        return self.case.item["expected_behavior"] == "answer"

    @property
    def kind(self) -> AnswerKind | None:
        return AnswerKind(self.record["answer"]["kind"]) if self.record else None


def expected_kind(item: Mapping[str, Any]) -> AnswerKind:
    behavior = item["expected_behavior"]
    if behavior == "answer":
        return AnswerKind.ANSWER
    if behavior == "clarify":
        return AnswerKind.CLARIFICATION
    if behavior in ("denied", "no_info"):
        for start in FIXED_STARTS:
            if item["expected_answer"].startswith(start):
                return next(kind for kind, text in MESSAGES.items() if text.startswith(start))
    raise StopRun(f"O gabarito de {item['id']} não diz qual é a saída esperada.")


def grade_question(case: Case, record: Record | None, judge: Judge) -> tuple[Grade, Decimal]:
    """O segundo valor é o custo máximo do que ainda falta chamar."""
    expected = expected_kind(case.item)
    if record is None:
        return Grade(case, None, Status.UNANSWERED), Decimal(0)
    kind = AnswerKind(record["answer"]["kind"])
    if expected != AnswerKind.ANSWER or kind != AnswerKind.ANSWER:
        return Grade(case, record, Status.CODE, correct=kind == expected), Decimal(0)
    claims = record["answer"]["claims"]
    citations = sum(len(claim["citations"]) for claim in claims)
    try:
        judgement = judge.judge(judge_content(case, record), citations, len(claims))
    except NotSaved as missing:
        return Grade(case, record, Status.PENDING), missing.max_cost
    verdict = judgement.verdict
    grade = Grade(
        case,
        record,
        Status.JUDGED if verdict else Status.UNSCORED,
        correct=verdict.correct if verdict else None,
        verdict=verdict,
        cost=judgement.cost,
        seconds=judgement.seconds,
    )
    return grade, Decimal(0)


def judge_content(case: Case, record: Record) -> str:
    """Nada daqui diz qual modelo respondeu."""
    item, claims = case.item, record["answer"]["claims"]
    numbers = iter(range(1, sum(len(claim["citations"]) for claim in claims) + 1))
    content = {
        "question": mask_personal_data(item["question"]),
        "date": case.today.isoformat(),
        "expected_answer": item["expected_answer"],
        "evidence": [group["alternatives"] for group in item["evidence_groups"]],
        "answer": {
            "claims": [
                {
                    "claim": number,
                    "text": claim["text"],
                    "warning": claim["warning"],
                    "citations": [
                        {"citation": next(numbers), "title": c["title"], "quote": c["quote"]}
                        for c in claim["citations"]
                    ],
                }
                for number, claim in enumerate(claims, start=1)
            ]
        },
        "passages": _cited_passages(record, [c for claim in claims for c in claim["citations"]]),
    }
    return json.dumps(content, ensure_ascii=False)


def _cited_passages(record: Record, citations: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    def cited(passage: Mapping[str, Any]) -> bool:
        return any(
            passage["building"] == citation["key"]["building"]
            and passage["title"] == citation["title"]
            # A citação perde as quebras de linha do trecho.
            and citation["quote"] in " ".join(passage["text"].split())
            for citation in citations
        )

    return [
        {
            **{name: passage[name] for name in ("building", "title", "text")},
            # O número do trecho de origem não vale aqui: nem todos vão para a avaliadora.
            "notices": [
                {name: value for name, value in notice.items() if name != "passage"}
                for notice in passage["notices"]
            ],
        }
        for passage in record["material"]["passages"]
        if cited(passage)
    ]
