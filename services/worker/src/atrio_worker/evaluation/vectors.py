"""Prepara os vetores dos trechos e das perguntas do gabarito. Sem a opção paga, só mostra o custo."""

import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from decimal import ROUND_UP, Decimal
from pathlib import Path

from atrio_worker.evaluation.run import Corpus, load_corpus, read_arguments
from atrio_worker.privacy import mask_personal_data
from atrio_worker.retrieval.bedrock import connect
from atrio_worker.retrieval.rules import InvalidRule
from atrio_worker.retrieval.vectors import InputType, VectorStore, fetch, missing_requests
from atrio_worker.spending.calls import PAID_OPTION, PaidCalls, Send
from atrio_worker.spending.errors import ServiceFailed, StopRun
from atrio_worker.spending.prices import dollars

LABELS = {InputType.DOCUMENT: "Trechos", InputType.QUERY: "Perguntas"}


def main(
    arguments: Sequence[str], env: Mapping[str, str] = os.environ, connect: Callable[[], Send] = connect
) -> int:
    folders = [argument for argument in arguments if argument != PAID_OPTION]
    paid = len(folders) < len(arguments)
    started = read_arguments(folders, env)
    if started is None:
        return 2
    folder, golden, config = started
    try:
        calls = PaidCalls(config, paid)
        store = VectorStore(config.data_folder)
        corpus = load_corpus(folder, config)
        texts = {InputType.DOCUMENT: _chunk_texts(corpus), InputType.QUERY: _questions(golden)}
        if not all(texts.values()):
            print("Nenhum documento ou nenhuma pergunta encontrados.", file=sys.stderr)
            return 2
        requests = {kind: missing_requests(store, texts[kind], kind) for kind in texts}
        for kind, label in LABELS.items():
            missing = sum(len(request.body["texts"]) for request in requests[kind])
            print(f"{label}: faltam {missing} de {len(set(texts[kind]))} vetores.")
        pending = [request for items in requests.values() for request in items]
        new = [request for request in pending if not calls.saved(request)]
        cost = sum(map(calls.max_cost, new), Decimal(0)).quantize(Decimal("0.0001"), ROUND_UP)
        print(f"Custo máximo do que falta: {dollars(cost)}.")
        if not pending:
            return 0
        if not paid:
            print(f"Nenhum serviço foi chamado. Para preparar os vetores, use {PAID_OPTION}.")
            return 0
        fetch(store, calls, pending, connect())
    except InvalidRule as error:
        print(f"A ficha tem uma mudança ou dúvida incompleta ou ambígua: {error}", file=sys.stderr)
        return 2
    except (StopRun, ServiceFailed) as error:
        print(f"{error} Os vetores já recebidos ficaram guardados.", file=sys.stderr)
        return 2
    print("Vetores prontos.")
    return 0


def _chunk_texts(corpus: Corpus) -> list[str]:
    return [chunk.search_text for version in corpus.versions.values() for chunk in version.chunks]


def _questions(golden: Path) -> list[str]:
    files = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(golden.glob("*.json"))]
    # Igual ao que `Search` faz antes de comparar.
    return [mask_personal_data(item["question"]) for data in files for item in data["questions"]]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
