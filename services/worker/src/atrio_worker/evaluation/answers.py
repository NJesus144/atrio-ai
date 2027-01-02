"""Responde às perguntas do gabarito com o Claude Haiku. Sem a opção paga, só mostra o custo."""

import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict
from decimal import ROUND_UP, Decimal
from pathlib import Path
from typing import Any

from atrio_worker.config import Config
from atrio_worker.evaluation.compare import SearchKind, choose, compare_searches, make_rankers
from atrio_worker.evaluation.report import MINIMUM_LABEL
from atrio_worker.evaluation.run import (
    Case,
    Corpus,
    Result,
    Runner,
    load_cases,
    load_corpus,
    print_failures,
    read_arguments,
)
from atrio_worker.generation.haiku import Haiku, connect
from atrio_worker.retrieval.rules import InvalidRule
from atrio_worker.spending.calls import PAID_OPTION, PaidCalls, Send
from atrio_worker.spending.errors import NotSaved, ServiceFailed, StopRun
from atrio_worker.spending.files import outside_repository, private_folder, write_file
from atrio_worker.spending.keys import Key, KeyName
from atrio_worker.spending.prices import dollars

# Cada falha deixa a reserva inteira no teto: com o serviço fora do ar, insistir gastaria o teto à toa.
MAX_SERVICE_FAILURES = 3


class Answers:
    """As respostas guardadas, um arquivo por pergunta."""

    def __init__(self, data_folder: Path) -> None:
        self._data = outside_repository(data_folder)
        self._folder = self._data / "answers"

    def save(self, result: Result, model: Haiku, search: SearchKind) -> None:
        private_folder(self._data)
        private_folder(self._folder)
        attempts = [
            {
                "error": error,
                "stop_reason": reply.body["stop_reason"],
                "input_tokens": reply.input_tokens,
                "output_tokens": reply.output_tokens,
                "cost": str(reply.cost),
                "seconds": reply.body["seconds"],
            }
            for error, reply in zip(result.errors, model.replies, strict=True)
        ]
        record: dict[str, Any] = {
            "id": result.question.id,
            "search": search,
            "answer": asdict(result.answer),
            "material": json.loads(model.requests[0].content) if model.requests else None,
            "attempts": attempts,
            "cost": str(sum((reply.cost for reply in model.replies), Decimal(0))),
            "seconds": round(sum(reply.body["seconds"] for reply in model.replies), 3),
            "failures": [
                {"kind": failure.kind, "document": failure.document} for failure in result.question.failures
            ],
        }
        write_file(self._path(result.question.id), json.dumps(record, ensure_ascii=False, indent=1))

    def read(self, question: str) -> dict[str, Any] | None:
        path = self._path(question)
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            raise StopRun(f"A resposta guardada não pode ser lida: {path}") from None

    def discard(self, question: str) -> None:
        self._path(question).unlink(missing_ok=True)

    def _path(self, question: str) -> Path:
        return self._folder / f"{question}.json"


def main(
    arguments: Sequence[str],
    env: Mapping[str, str] = os.environ,
    connect: Callable[[Key], Send] = connect,
) -> int:
    given = [argument for argument in arguments if argument != PAID_OPTION]
    paid = len(given) < len(arguments)
    started = read_arguments(given[:2], env)
    if started is None:
        return 2
    folder, golden, config = started
    try:
        calls = PaidCalls(config, paid)
        cases = select_cases(load_cases(golden), given[2:])
        corpus = load_corpus(folder, config)
        if not cases or not corpus.versions:
            raise StopRun("Nenhum documento ou nenhuma pergunta encontrados.")
        search = choose(compare_searches(corpus, golden, config))
        if search is None:
            raise StopRun(
                f"Nenhuma busca foi escolhida: nenhuma chegou a {MINIMUM_LABEL} sem falha grave. "
                "O modelo não foi chamado. Veja o relatório de atrio_worker.evaluation.compare."
            )
        return _answer(corpus, config, cases, search, calls, connect if paid else None)
    except InvalidRule as error:
        print(f"A ficha tem uma mudança ou dúvida incompleta ou ambígua: {error}", file=sys.stderr)
    except StopRun as stop:
        print(stop, file=sys.stderr)
    return 2


def _answer(
    corpus: Corpus,
    config: Config,
    cases: Sequence[Case],
    search: SearchKind,
    calls: PaidCalls,
    connect: Callable[[Key], Send] | None,
) -> int:
    runner = Runner(corpus, config, make_rankers(config)[search])
    done: list[tuple[Result, Haiku]] = []
    missing: list[Case] = []
    cost = Decimal(0)
    for case in cases:
        model = Haiku(calls, config)
        try:
            done.append((runner.run(case, model), model))
        except NotSaved as needed:
            missing.append(case)
            cost += needed.max_cost
    print(f"Busca escolhida: {search}.")
    print(f"Perguntas: faltam {len(missing)} de {len(cases)}.")
    print(f"Custo máximo do que falta: {dollars(cost.quantize(Decimal('0.0001'), ROUND_UP))}.")
    if connect is None:
        print(f"Nenhum serviço foi chamado. Para responder, use {PAID_OPTION}.")
        return 0

    answers = Answers(config.data_folder)
    # O que está guardado delas é de outro pedido, como o de instruções antigas.
    for case in missing:
        answers.discard(case.item["id"])
    for result, model in done:
        answers.save(result, model, search)
    pending = [case.item["id"] for case in missing]
    service_failures = 0
    try:
        send = connect(calls.key(KeyName.ANTHROPIC)) if missing else None
        for case in missing:
            model = Haiku(calls, config, send)
            try:
                result = runner.run(case, model)
            except ServiceFailed as error:
                print(f"{case.item['id']}: {error}", file=sys.stderr)
                service_failures += 1
                if service_failures == MAX_SERVICE_FAILURES:
                    raise StopRun(f"O serviço falhou {service_failures} vezes. A execução parou.") from None
                continue
            # Antes de gravar: se a gravação falhar, a falha grave ainda aparece.
            done.append((result, model))
            answers.save(result, model, search)
            pending.remove(case.item["id"])
    except StopRun as stop:
        print(stop, file=sys.stderr)
    print(f"Respondidas: {len(cases) - len(pending)} de {len(cases)}.")
    if pending:
        print(
            f"Pendentes, sem contar como erro de qualidade: {', '.join(pending)}. "
            "Rode de novo para continuar: o que já foi respondido não é cobrado outra vez.",
            file=sys.stderr,
        )
    return print_failures([result.question for result, _ in done]) or (2 if pending else 0)


def select_cases(cases: Sequence[Case], ids: Sequence[str]) -> list[Case]:
    unknown = set(ids) - {case.item["id"] for case in cases}
    if unknown:
        raise StopRun(f"O gabarito não tem: {', '.join(sorted(unknown))}. Nenhum serviço foi chamado.")
    return [case for case in cases if not ids or case.item["id"] in ids]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
