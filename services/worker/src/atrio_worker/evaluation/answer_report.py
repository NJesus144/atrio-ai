"""Relatório da qualidade das respostas, em Markdown."""

from collections.abc import Callable, Sequence
from decimal import ROUND_UP, Decimal
from fractions import Fraction
from statistics import median
from typing import Any

from atrio_worker.evaluation.checks import Kind
from atrio_worker.evaluation.compare import Results, SearchKind
from atrio_worker.evaluation.grades import Grade, Status, expected_kind
from atrio_worker.evaluation.report import MINIMUM, mean_found, measured_questions, percent
from atrio_worker.evaluation.run import Question
from atrio_worker.generation.answer import AnswerKind
from atrio_worker.ingestion.report import Row, section
from atrio_worker.spending.prices import dollars

CITATION_MINIMUM = Fraction(90, 100)
ACCESS = "acesso"
OLD_RULE = "regra antiga"
DOUBT = "dúvida sem aviso"
FALSE_CITATION = "citação falsa"
SERIOUS = {
    Kind.FORBIDDEN_IN_SEARCH: ACCESS,
    Kind.FORBIDDEN_IN_MATERIAL: ACCESS,
    Kind.FORBIDDEN_IN_ANSWER: ACCESS,
    Kind.MUST_NOT_RETRIEVE: ACCESS,
    Kind.DENIED_EVIDENCE: ACCESS,
    Kind.OLD_TEXT: OLD_RULE,
    Kind.UNMARKED_DOUBT: DOUBT,
    Kind.FALSE_CITATION: FALSE_CITATION,
}


def serious_failures(grades: Sequence[Grade]) -> list[tuple[str, str, str]]:
    """As que o código encontrou quando a resposta foi dada."""
    return [
        (grade.id, failure["kind"], failure["document"])
        for grade in grades
        if grade.record
        for failure in grade.record["failures"]
    ]


def write_answer_report(
    grades: Sequence[Grade], results: Results, search: SearchKind, judge_spent: Decimal
) -> str:
    missing = [grade for grade in grades if grade.correct is None]
    sections = [
        "# Relatório das respostas",
        f"As {len(grades)} perguntas avaliadas são do grupo de ajuste: o resultado é indicativo, "
        "não uma medida final.",
        f"Busca escolhida: {search}.",
    ]
    if missing:
        sections.append(
            f"**Medida incompleta: faltam as notas de {len(missing)} de {len(grades)} perguntas.**"
        )
    sections += [
        _measures(grades, results, search),
        _groups(grades, results, search),
        _sizes(grades),
        _behavior(grades),
        _serious(grades),
        section(
            "Perguntas sem nota",
            ("Pergunta", "Motivo"),
            [(grade.id, grade.status.value) for grade in missing],
        ),
        section(
            "O que errou",
            ("Pergunta", "Tipo", "Etapa", "Saída", "Problema"),
            _errors(grades, {question.id: question for question in results[search]}),
        ),
        _spending(grades, judge_spent),
    ]
    return "\n\n".join(sections) + "\n"


def _search_questions(grades: Sequence[Grade], results: Results, kind: SearchKind) -> list[Question]:
    ids = {grade.id for grade in grades}
    return measured_questions([question for question in results[kind] if question.id in ids])


def _found(questions: Sequence[Question]) -> str:
    evidence = [item for question in questions for item in question.evidence]
    if not evidence:
        return "-"
    mean = percent(mean_found(questions, lambda e: e.in_search))
    return f"{mean}, média por pergunta ({sum(e.in_search for e in evidence)} de {len(evidence)} evidências)"


def _ratio(part: int, total: int) -> str:
    return f"{percent(Fraction(part, total))} ({part} de {total})" if total else "-"


def _answer_counts(grades: Sequence[Grade]) -> list[tuple[int, int]]:
    """Resposta, citação que sustenta e cobertura: quantos passam e o total."""
    wanted = [grade for grade in grades if grade.wants_answer]
    verdicts = [grade.verdict for grade in wanted if grade.verdict]
    supports = [item for verdict in verdicts for item in verdict.supports]
    return [
        (sum(bool(grade.correct) for grade in wanted), len(wanted)),
        (sum(supports), len(supports)),
        (sum(v.supported_facts for v in verdicts), sum(v.facts for v in verdicts)),
    ]


def _complete(grades: Sequence[Grade]) -> bool:
    return all(grade.correct is not None for grade in grades if grade.wants_answer)


def _marked(value: str, complete: bool) -> str:
    return value if complete else f"{value}, incompleta"


def _measures(grades: Sequence[Grade], results: Results, search: SearchKind) -> str:
    def reached(part: Fraction, minimum: Fraction) -> str:
        return "sim" if part >= minimum else "não"

    rows: list[Row] = []
    for label, kind in (("Busca por palavras", SearchKind.WORDS), (f"Busca escolhida ({search})", search)):
        questions = _search_questions(grades, results, kind)
        mean = mean_found(questions, lambda e: e.in_search)
        status = reached(mean, MINIMUM) if questions else "-"
        rows.append((label, _found(questions), f"{float(MINIMUM):.0%}", status))
    complete = _complete(grades)
    for label, (part, total), minimum in zip(
        ("Resposta correta e completa", "Citação que sustenta", "Cobertura"),
        _answer_counts(grades),
        (MINIMUM, CITATION_MINIMUM, CITATION_MINIMUM),
        strict=True,
    ):
        status = "incompleta" if not complete else reached(Fraction(part, total), minimum) if total else "-"
        rows.append((label, _marked(_ratio(part, total), complete), f"{float(minimum):.0%}", status))
    return section("Medidas", ("Medida", "Quantidade", "Mínimo", "Chegou"), rows)


def _groups(grades: Sequence[Grade], results: Results, search: SearchKind) -> str:
    groups: list[tuple[str, Sequence[Grade]]] = [("Geral", grades)]
    names: list[tuple[str, Callable[[Grade], str]]] = [
        ("Prédio", lambda g: g.case.building),
        ("Tipo", lambda g: g.case.item["category"]),
    ]
    for label, name in names:
        groups += [
            (f"{label}: {value}", [grade for grade in grades if name(grade) == value])
            for value in sorted({name(grade) for grade in grades})
        ]
    rows: list[Row] = []
    for group, items in groups:
        complete = _complete(items)
        others = [grade for grade in items if not grade.wants_answer]
        hits = f"{sum(bool(g.correct) for g in others)} de {len(others)}" if others else "-"
        rows.append(
            (
                group,
                len(items),
                _found(_search_questions(items, results, SearchKind.WORDS)),
                _found(_search_questions(items, results, search)),
                *(_marked(_ratio(*count), complete) if count[1] else "-" for count in _answer_counts(items)),
                _marked(hits, all(g.correct is not None for g in others)),
                len(serious_failures(items)),
            )
        )
    header = (
        "Grupo",
        "Perguntas",
        "Busca por palavras",
        "Busca escolhida",
        "Resposta",
        "Citação que sustenta",
        "Cobertura",
        "Comportamento",
        "Falhas graves",
    )
    return section("Por prédio e por tipo", header, rows)


def _sizes(grades: Sequence[Grade]) -> str:
    """Só as respostas com afirmações: os textos fixos não são do modelo."""
    answers = [
        grade.record["answer"]["claims"]
        for grade in grades
        if grade.record and grade.record["answer"]["claims"]
    ]
    rows: list[Row] = []
    if answers:
        for label, sizes in (
            ("Palavras por resposta", [sum(len(c["text"].split()) for c in claims) for claims in answers]),
            ("Afirmações por resposta", [len(claims) for claims in answers]),
            ("Citações repetidas por resposta", [_repeated(claims) for claims in answers]),
        ):
            rows.append((label, f"{median(sizes):g}".replace(".", ","), max(sizes)))
    return section("Tamanho das respostas", ("Medida", "Mediana", "Maior"), rows)


def _repeated(claims: Sequence[dict[str, Any]]) -> int:
    quotes = [(str(c["key"]), c["quote"]) for claim in claims for c in claim["citations"]]
    return len(quotes) - len(set(quotes))


def _behavior(grades: Sequence[Grade]) -> str:
    rows = [
        (
            grade.id,
            grade.case.item["category"],
            expected_kind(grade.case.item).value,
            grade.kind.value if grade.kind else "-",
            "sem nota" if grade.correct is None else "acertou" if grade.correct else "errou",
            grade.record["answer"]["text"]
            if grade.record and grade.kind == AnswerKind.CLARIFICATION
            else "-",
        )
        for grade in grades
        if not grade.wants_answer
    ]
    header = ("Pergunta", "Tipo", "Esperado", "Saída", "Resultado", "Esclarecimento pedido")
    return (
        section("Comportamento, caso a caso", header, rows)
        + "\n\nO código confere só o tipo da saída. Se as opções fazem sentido, quem diz é a pessoa."
    )


def _serious(grades: Sequence[Grade]) -> str:
    failures = serious_failures(grades)
    suspects = [grade.id for grade in grades if grade.verdict and grade.verdict.old_rule]
    counts = [
        (name, sum(SERIOUS[Kind(kind)] == name for _, kind, _ in failures), 0)
        for name in (ACCESS, OLD_RULE, DOUBT, FALSE_CITATION)
    ]
    counts.append(("regra antiga, suspeita da avaliadora para a pessoa conferir", len(suspects), 0))
    found: list[Row] = [*failures, *((name, "suspeita de regra antiga", "-") for name in suspects)]
    unanswered = sum(grade.record is None for grade in grades)
    note = f"\n\nIncompleta: {unanswered} perguntas sem resposta não foram conferidas." if unanswered else ""
    return (
        section("Falhas graves", ("Falha", "Quantidade", "Máximo"), counts)
        + note
        + "\n\n"
        + section("Falhas graves, uma a uma", ("Pergunta", "Falha", "Documento"), found)
    )


def _errors(grades: Sequence[Grade], questions: dict[str, Question]) -> list[Row]:
    rows: list[Row] = []
    for grade in grades:
        if grade.record is None:
            continue
        verdict = grade.verdict
        problems: list[str] = []
        if grade.correct is False:
            problems.append(
                f"{verdict.grade}: {verdict.reason}" if verdict else "saída diferente da esperada"
            )
        unsupported = verdict.supports.count(False) if verdict else 0
        if unsupported:
            problems.append(f"{unsupported} citações não sustentam")
        uncovered = verdict.facts - verdict.supported_facts if verdict else 0
        if uncovered:
            problems.append(f"{uncovered} fatos sem apoio")
        if not problems:
            continue
        rows.append(
            (
                grade.id,
                grade.case.item["category"],
                _stage(grade, questions[grade.id]),
                grade.kind.value if grade.kind else "-",
                "; ".join(problems),
            )
        )
    return rows


def _stage(grade: Grade, question: Question) -> str:
    if grade.kind == AnswerKind.FAILURE:
        return "falhou"
    if grade.correct:
        return "a citação não sustenta"
    if grade.wants_answer:
        # O que não chegou ao modelo. O texto que as regras atuais tiram de propósito não é perda.
        lost = [e for e in question.evidence if not e.in_material and not e.old_quote]
        if lost:
            return "o material perdeu" if all(e.delivered for e in lost) else "a busca não trouxe"
    return "o modelo errou"


def _spending(grades: Sequence[Grade], judge_spent: Decimal) -> str:
    def money(value: Decimal) -> str:
        return dollars(value.quantize(Decimal("0.000001"), ROUND_UP))

    def seconds(value: float) -> str:
        return f"{value:.1f}".replace(".", ",")

    rows: list[Row] = [
        (
            grade.id,
            money(Decimal(grade.record["cost"])),
            seconds(grade.record["seconds"]),
            money(grade.cost),
            seconds(grade.seconds),
        )
        for grade in grades
        if grade.record and grade.status != Status.UNANSWERED
    ]
    answers = sum((Decimal(g.record["cost"]) for g in grades if g.record), Decimal(0))
    judged = sum((grade.cost for grade in grades), Decimal(0))
    return (
        f"Gasto: respostas {money(answers)}; avaliadora nestas perguntas {money(judged)}; "
        f"avaliadora no total, somando todas as execuções, {money(judge_spent)}.\n\n"
        + section(
            "Gasto e tempo por pergunta",
            ("Pergunta", "Resposta", "Segundos", "Avaliação", "Segundos"),
            rows,
        )
    )
