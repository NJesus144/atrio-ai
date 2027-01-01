"""Avalia as respostas guardadas e grava o relatório. Sem a opção paga, só mostra o custo."""

import os
import sys
from collections.abc import Callable, Mapping, Sequence
from decimal import ROUND_UP, Decimal
from pathlib import Path

from atrio_worker.config import Config
from atrio_worker.evaluation.answer_report import serious_failures, write_answer_report
from atrio_worker.evaluation.answers import MAX_SERVICE_FAILURES, Answers, select_cases
from atrio_worker.evaluation.compare import Results, SearchKind, choose, compare_searches
from atrio_worker.evaluation.grades import Grade, Record, Status, grade_question
from atrio_worker.evaluation.judge import Judge, connect
from atrio_worker.evaluation.run import Case, load_cases, load_corpus, read_arguments
from atrio_worker.local import REPORTS
from atrio_worker.retrieval.rules import InvalidRule
from atrio_worker.spending.calls import PAID_OPTION, PaidCalls, Send
from atrio_worker.spending.errors import ServiceFailed, StopRun
from atrio_worker.spending.keys import Key, KeyName
from atrio_worker.spending.prices import Budget, dollars


def main(
    arguments: Sequence[str],
    env: Mapping[str, str] = os.environ,
    connect: Callable[[Key], Send] = connect,
    reports: Path = REPORTS,
) -> int:
    given = [argument for argument in arguments if argument != PAID_OPTION]
    paid = len(given) < len(arguments)
    started = read_arguments(given[:2], env)
    if started is None:
        return 2
    folder, golden, config = started
    try:
        calls = PaidCalls(config, paid)
        cases = load_cases(golden)
        # Só limita o que é chamado: o relatório cobre sempre o gabarito inteiro.
        chosen = {case.item["id"] for case in select_cases(cases, given[2:])}
        corpus = load_corpus(folder, config)
        if not cases or not corpus.versions:
            raise StopRun("Nenhum documento ou nenhuma pergunta encontrados.")
        results = compare_searches(corpus, golden, config)
        search = choose(results)
        if search is None:
            raise StopRun(
                "Nenhuma busca foi escolhida. Veja o relatório de atrio_worker.evaluation.compare. "
                "A avaliadora não foi chamada."
            )
        records = _read_records(config, cases, search)
        return _judge(cases, chosen, records, results, search, calls, connect if paid else None, reports)
    except InvalidRule as error:
        print(f"A ficha tem uma mudança ou dúvida incompleta ou ambígua: {error}", file=sys.stderr)
    except StopRun as stop:
        print(stop, file=sys.stderr)
    return 2


def _read_records(config: Config, cases: Sequence[Case], search: SearchKind) -> dict[str, Record]:
    answers = Answers(config.data_folder)
    records = {case.item["id"]: answers.read(case.item["id"]) for case in cases}
    other = [name for name, record in records.items() if record and record["search"] != search]
    if other:
        raise StopRun(
            f"Estas respostas não vieram da busca escolhida ({search}): {', '.join(other)}. "
            "Responda de novo com atrio_worker.evaluation.answers. A avaliadora não foi chamada."
        )
    return {name: record for name, record in records.items() if record}


def _judge(
    cases: Sequence[Case],
    chosen: set[str],
    records: Mapping[str, Record],
    results: Results,
    search: SearchKind,
    calls: PaidCalls,
    connect: Callable[[Key], Send] | None,
    reports: Path,
) -> int:
    graded: dict[str, Grade] = {}
    missing: list[Case] = []
    cost = Decimal(0)
    for case in cases:
        grade, needed = grade_question(case, records.get(case.item["id"]), Judge(calls))
        graded[grade.id] = grade
        if grade.status == Status.PENDING and grade.id in chosen:
            missing.append(case)
            cost += needed
    by_judge = sum(
        g.status not in (Status.CODE, Status.UNANSWERED) and g.id in chosen for g in graded.values()
    )
    print(f"Respostas guardadas: {len(records)} de {len(cases)}.")
    print(f"Notas da avaliadora: faltam {len(missing)} de {by_judge}.")
    print(f"Custo máximo do que falta: {dollars(cost.quantize(Decimal('0.0001'), ROUND_UP))}.")
    if missing and connect is None:
        print(f"Nenhum serviço foi chamado. Para avaliar, use {PAID_OPTION}.")
        return 0

    service_failures = 0
    try:
        if missing and connect:
            judge = Judge(calls, connect(calls.key(KeyName.OPENAI)))
            for case in missing:
                try:
                    grade, _ = grade_question(case, records[case.item["id"]], judge)
                except ServiceFailed as error:
                    print(f"{case.item['id']}: {error}", file=sys.stderr)
                    service_failures += 1
                    if service_failures == MAX_SERVICE_FAILURES:
                        raise StopRun(
                            f"O serviço falhou {service_failures} vezes. A execução parou."
                        ) from None
                    continue
                graded[grade.id] = grade
    except StopRun as stop:
        print(stop, file=sys.stderr)

    grades = list(graded.values())
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / "answers.md"
    text = write_answer_report(grades, results, search, calls.spent(Budget.JUDGE))
    report.write_text(text, encoding="utf-8")
    print(f"Relatório gravado em {report}")
    unscored = [g.id for g in grades if g.correct is None]
    if unscored:
        print(f"Medida incompleta: sem nota em {', '.join(unscored)}.", file=sys.stderr)
    failures = serious_failures(grades)
    for question, kind, document in failures:
        print(f"FALHA GRAVE em {question}: {kind} ({document})", file=sys.stderr)
    return 1 if failures else 2 if unscored else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
