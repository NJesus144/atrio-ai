"""Compara as três buscas no gabarito, só com os vetores guardados, sem rede e sem custo."""

import os
import sys
from collections.abc import Mapping, Sequence
from enum import StrEnum
from fractions import Fraction
from pathlib import Path

from atrio_worker.config import Config
from atrio_worker.evaluation.report import (
    MINIMUM,
    MINIMUM_LABEL,
    NOTICE,
    mean_found,
    measured_questions,
    measures,
    percent,
)
from atrio_worker.evaluation.run import (
    MEASURED_RESULTS,
    Corpus,
    Question,
    load_corpus,
    print_failures,
    read_arguments,
    run_questions,
)
from atrio_worker.ingestion.report import section
from atrio_worker.local import REPORTS
from atrio_worker.retrieval.meaning import FusionRanker, MeaningRanker
from atrio_worker.retrieval.rules import InvalidRule
from atrio_worker.retrieval.search import Ranker
from atrio_worker.retrieval.vectors import VectorStore
from atrio_worker.retrieval.words import WordRanker
from atrio_worker.spending.errors import StopRun

# O que as duas juntas precisam ganhar de uma busca mais simples.
MINIMUM_GAIN = Fraction(5, 100)
NEAR = 30
BANDS = (f"1 a {MEASURED_RESULTS}", f"{MEASURED_RESULTS + 1} a {NEAR}", f"depois de {NEAR}", "ausente")


class SearchKind(StrEnum):
    """Da mais simples para a menos simples."""

    WORDS = "por palavras"
    MEANING = "por significado"
    BOTH = "as duas juntas"


type Results = Mapping[SearchKind, Sequence[Question]]


def compare_searches(corpus: Corpus, golden: Path, config: Config) -> Results:
    return {
        kind: run_questions(corpus, golden, config, ranker) for kind, ranker in make_rankers(config).items()
    }


def make_rankers(config: Config) -> dict[SearchKind, Ranker]:
    words, meaning = WordRanker(), MeaningRanker(VectorStore(config.data_folder))
    return {
        SearchKind.WORDS: words,
        SearchKind.MEANING: meaning,
        SearchKind.BOTH: FusionRanker(words, meaning),
    }


def choose(results: Results) -> SearchKind | None:
    scores = {kind: _score(results[kind]) for kind in SearchKind if not _has_failure(results[kind])}
    reached = [kind for kind, score in scores.items() if score >= MINIMUM]
    simpler = [kind for kind in reached if kind != SearchKind.BOTH]
    if SearchKind.BOTH in reached and all(
        scores[SearchKind.BOTH] - scores[kind] >= MINIMUM_GAIN for kind in simpler
    ):
        return SearchKind.BOTH
    return simpler[0] if simpler else None


def write_comparison(results: Results) -> str:
    chosen = choose(results)
    measured = {kind: measured_questions(questions) for kind, questions in results.items()}
    positions = [
        (question.id, " ou ".join(evidence[0].documents), *(_band(item.position) for item in evidence))
        for same in zip(*measured.values(), strict=True)
        for question in same[:1]
        for evidence in zip(*(item.evidence for item in same), strict=True)
    ]
    bands = [
        (band, *(sum(row[column] == band for row in positions) for column in range(2, 2 + len(results))))
        for band in BANDS
    ]
    sections = [
        "# Comparação das buscas",
        NOTICE,
        f"**Busca escolhida: {chosen.value}.**"
        if chosen
        else f"**Nenhuma busca foi escolhida: nenhuma chegou a {MINIMUM_LABEL} sem falha grave.**",
        f"Vale a mais simples que chega a {MINIMUM_LABEL}, sem arredondar. As duas juntas só vencem uma mais "
        f"simples que também chegou se ganharem {MINIMUM_GAIN * 100} pontos ou mais. "
        "Busca com falha grave não é escolhida.",
        section(
            "Resultado",
            (
                "Busca",
                f"Evidências nos {MEASURED_RESULTS} trechos",
                f"Chegou a {MINIMUM_LABEL}",
                "Falhas graves",
            ),
            [
                (
                    kind.value,
                    percent(_score(questions)),
                    "sim" if _score(questions) >= MINIMUM else "não",
                    sum(len(question.failures) for question in questions),
                )
                for kind, questions in results.items()
            ],
        ),
        section(
            "Falhas graves",
            ("Busca", "Pergunta", "Falha", "Documento"),
            [
                (kind.value, failure.question, failure.kind.value, failure.document)
                for kind, questions in results.items()
                for question in questions
                for failure in question.failures
            ],
        ),
        section("Evidências por posição", ("Posição", *results), bands),
        section("Posição de cada evidência", ("Pergunta", "Evidência", *results), positions),
    ]
    for kind, questions in measured.items():
        sections += [
            measures(f"Busca {kind.value}: antes das regras atuais", questions, lambda e: e.in_search),
            measures(f"Busca {kind.value}: depois das regras atuais", questions, lambda e: e.in_material),
        ]
    return "\n\n".join(sections) + "\n"


def main(arguments: Sequence[str], env: Mapping[str, str] = os.environ, reports: Path = REPORTS) -> int:
    started = read_arguments(arguments, env)
    if started is None:
        return 2
    folder, golden, config = started
    try:
        results = compare_searches(load_corpus(folder, config), golden, config)
    except InvalidRule as error:
        print(f"A ficha tem uma mudança ou dúvida incompleta ou ambígua: {error}", file=sys.stderr)
        return 2
    except StopRun as stop:
        print(stop, file=sys.stderr)
        return 2
    questions = [question for items in results.values() for question in items]
    if not questions:
        print("Nenhum documento ou nenhuma pergunta encontrados.", file=sys.stderr)
        return 2
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / "search-comparison.md"
    report.write_text(write_comparison(results), encoding="utf-8")
    print(f"Relatório gravado em {report}")
    return print_failures(questions)


def _score(questions: Sequence[Question]) -> Fraction:
    return mean_found(measured_questions(questions), lambda evidence: evidence.in_search)


def _has_failure(questions: Sequence[Question]) -> bool:
    return any(question.failures for question in questions)


def _band(position: int | None) -> str:
    if position is None:
        return BANDS[3]
    return BANDS[0] if position <= MEASURED_RESULTS else BANDS[1] if position <= NEAR else BANDS[2]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
