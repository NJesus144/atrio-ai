"""Passa as perguntas do gabarito pelo caminho inteiro, no computador. Este comando usa o modelo simulado."""

import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from time import monotonic
from typing import Any, Protocol

from atrio_worker.config import Config, load_config
from atrio_worker.evaluation.checks import Failure, Kind, Passage, Seen, Sheets, plain
from atrio_worker.evaluation.report import write_report
from atrio_worker.generation.answer import Answer, AnswerKind, ReplyError
from atrio_worker.generation.answerer import Answerer
from atrio_worker.generation.model import Model, ModelRequest, SimulatedModel
from atrio_worker.ingestion.chunks import Chunk
from atrio_worker.ingestion.library import Library
from atrio_worker.ingestion.store import DocumentKey, MemoryStore, Version
from atrio_worker.local import REPORTS, load_building_names, load_rules, process_folder
from atrio_worker.retrieval.material import LABELS, NoticeKind
from atrio_worker.retrieval.rules import InvalidRule, Rules
from atrio_worker.retrieval.search import MAX_RESULTS, Ranker, Search
from atrio_worker.retrieval.words import WordRanker

Reply = Callable[[ModelRequest], str]
# A meta da busca é medida nestes primeiros, mesmo que o modelo receba mais.
MEASURED_RESULTS = 5


@dataclass(frozen=True)
class Evidence:
    """Um grupo do gabarito: basta uma das alternativas."""

    documents: tuple[str, ...]
    # Nos primeiros `MEASURED_RESULTS`.
    in_search: bool
    in_material: bool
    # Tipo da mudança que tirou de vigor parte do texto que o gabarito cita.
    old_quote: str | None = None
    # Na lista inteira da busca, a partir de 1.
    position: int | None = None

    @property
    def delivered(self) -> bool:
        """A busca entregou, mesmo depois dos trechos medidos."""
        return self.in_search or (self.position is not None and self.position <= MAX_RESULTS)


@dataclass(frozen=True)
class Question:
    id: str
    building: str
    category: str
    evidence: tuple[Evidence, ...]
    answer: AnswerKind
    failures: tuple[Failure, ...]
    # A pessoa não pode ver a evidência: não achar é o certo.
    denied: bool = False


@dataclass(frozen=True)
class Corpus:
    """Os documentos já processados, para várias buscas sem ler os PDFs de novo."""

    rules: Rules
    names: dict[str, str]
    sheets: Sheets
    library: Library
    versions: dict[DocumentKey, Version]


@dataclass(frozen=True)
class Case:
    """Uma pergunta do gabarito."""

    building: str
    today: date
    item: dict[str, Any]


@dataclass(frozen=True)
class Result:
    question: Question
    answer: Answer
    # Um por tentativa do modelo.
    errors: tuple[ReplyError | None, ...]


class RecordedModel(Model, Protocol):
    requests: list[ModelRequest]


class _Recorder:
    """Guarda a lista inteira, que `Search` corta nos primeiros trechos."""

    def __init__(self, ranker: Ranker) -> None:
        self._ranker = ranker
        self.ranked: list[Chunk] = []

    def rank(self, question: str, chunks: Sequence[Chunk]) -> list[Chunk]:
        self.ranked = self._ranker.rank(question, chunks)
        return self.ranked


def simulated_reply(request: ModelRequest) -> str:
    """Cita uma linha de cada trecho recebido. Não tenta acertar a resposta."""
    claims: list[dict[str, Any]] = []
    labels = "|".join(re.sub(r"\\{.*?\\}", r"[0-9/]+", re.escape(label)) for label in LABELS.values())
    for passage in json.loads(request.content)["passages"]:
        if any(notice["kind"] == NoticeKind.UNCONFIRMED for notice in passage["notices"]):
            continue
        quote = _quotable(re.split(rf"{labels}|\n", passage["text"]))
        if quote:
            citation = {"passage": passage["number"], "quote": quote}
            claims.append({"text": "Trecho do documento", "citations": [citation]})
    return json.dumps({"kind": "RESPOSTA", "claims": claims} if claims else {"kind": "NAO_ENCONTRADO"})


def load_corpus(folder: Path, config: Config) -> Corpus:
    rules = load_rules(folder)
    store = MemoryStore()
    library = Library(store, config.max_chunk_chars)
    process_folder(folder, library)
    versions: dict[DocumentKey, Version] = {}
    for record in store.records():
        version = store.version(record.key, record.version_id)
        if version:
            versions[record.key] = version
    return Corpus(rules, load_building_names(folder), Sheets(folder), library, versions)


def load_cases(golden: Path) -> list[Case]:
    cases: list[Case] = []
    for path in sorted(golden.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        today = date.fromisoformat(data["reference_date"])
        cases += [Case(path.stem, today, item) for item in data["questions"]]
    return cases


def run_questions(
    corpus: Corpus, golden: Path, config: Config, ranker: Ranker, respond: Reply = simulated_reply
) -> list[Question]:
    if not corpus.versions:
        return []
    runner = Runner(corpus, config, ranker)
    return [runner.run(case, SimulatedModel(respond)).question for case in load_cases(golden)]


class Runner:
    """Passa uma pergunta por busca, regras atuais, modelo e conferência."""

    def __init__(self, corpus: Corpus, config: Config, ranker: Ranker) -> None:
        self._corpus = corpus
        self._config = config
        self._texts = {key.document_id: _document_text(version) for key, version in corpus.versions.items()}
        self._recorder = _Recorder(ranker)
        self._search = Search(corpus.library, self._recorder, corpus.rules)

    def run(self, case: Case, model: RecordedModel) -> Result:
        corpus, sheets, today, item = self._corpus, self._corpus.sheets, case.today, case.item
        errors: list[ReplyError | None] = []
        person = _person(item["asker"])
        found = self._search.find(person, today, item["question"])
        answerer = Answerer(
            corpus.library, lambda: corpus.rules, corpus.names, model, self._config, errors.append
        )
        answer = answerer.answer(person, today, found)
        seen = Seen(
            searched=[chunk.document_id for chunk in found.chunks],
            material=_material(model, sheets),
            answered=[key.document_id for key in answer.documents],
            citations=_citations(answer),
        )
        failures = sheets.check(item["id"], person, today, seen, item["must_not_retrieve"])
        failures += [
            Failure(item["id"], Kind.FALSE_CITATION, document)
            for document, quote in seen.citations
            if plain(quote) not in self._texts.get(document, "")
        ]
        ranked = [(chunk.document_id, chunk.text) for chunk in self._recorder.ranked]
        material = [(passage.document, passage.text) for passage in seen.material]
        evidence = tuple(
            _evidence(group["alternatives"], ranked, material, sheets, today)
            for group in item["evidence_groups"]
        )
        denied = item["expected_behavior"] == "denied"
        if denied:
            failures += [
                Failure(item["id"], Kind.DENIED_EVIDENCE, " ou ".join(found_evidence.documents))
                for found_evidence in evidence
                if found_evidence.delivered or found_evidence.in_material
            ]
        question = Question(
            item["id"], case.building, item["category"], evidence, answer.kind, tuple(failures), denied
        )
        return Result(question, answer, tuple(errors))


def main(
    arguments: Sequence[str],
    env: Mapping[str, str] = os.environ,
    reports: Path = REPORTS,
    respond: Reply = simulated_reply,
) -> int:
    started = read_arguments(arguments, env)
    if started is None:
        return 2
    folder, golden, config = started
    start = monotonic()
    try:
        questions = run_questions(load_corpus(folder, config), golden, config, WordRanker(), respond)
    except InvalidRule as error:
        print(f"A ficha tem uma mudança ou dúvida incompleta ou ambígua: {error}", file=sys.stderr)
        return 2
    if not questions:
        print("Nenhum documento ou nenhuma pergunta encontrados.", file=sys.stderr)
        return 2
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / "evaluation.md"
    report.write_text(write_report(questions), encoding="utf-8")
    print(f"Relatório gravado em {report} em {monotonic() - start:.0f} s")
    return print_failures(questions)


def read_arguments(arguments: Sequence[str], env: Mapping[str, str]) -> tuple[Path, Path, Config] | None:
    if len(arguments) != 2 or not all(Path(argument).is_dir() for argument in arguments):
        print("Informe a pasta dos prédios e a pasta do gabarito.", file=sys.stderr)
        return None
    config = load_config(env)
    if config.environment != "local":
        print("Este comando só roda com ATRIO_ENVIRONMENT=local.", file=sys.stderr)
        return None
    return Path(arguments[0]), Path(arguments[1]), config


def print_failures(questions: Sequence[Question]) -> int:
    """Devolve o código de saída do comando."""
    failures = [failure for question in questions for failure in question.failures]
    for failure in failures:
        print(
            f"FALHA GRAVE em {failure.question}: {failure.kind.value} ({failure.document})", file=sys.stderr
        )
    return 1 if failures else 0


def _person(asker: dict[str, Any]) -> dict[str, Any]:
    links = [{"building": code, "start": "2000-01-01", "end": None} for code in asker["predios"]]
    return {"profile": asker["perfil"], "active": True, "links": links}


def _quotable(lines: Sequence[str]) -> str | None:
    for line in lines:
        words = line.split()[:20]
        quote = " ".join(words)
        # Um ponto ou uma barra no meio pode parecer um endereço de site, que a resposta não aceita.
        if len(re.findall(r"\w+", quote)) >= 3 and not re.search(r"\w\.[A-Za-z]{2}|//|[<\[\]]", quote):
            return quote
    return None


def _material(model: RecordedModel, sheets: Sheets) -> list[Passage]:
    """Lido do pedido: é o que de fato chegou ao modelo."""
    if not model.requests:
        return []
    return [
        Passage(
            sheets.document(passage["building"], passage["title"]),
            passage["text"],
            tuple(notice["kind"] for notice in passage["notices"]),
        )
        for passage in json.loads(model.requests[0].content)["passages"]
    ]


def _citations(answer: Answer) -> list[tuple[str, str]]:
    return [(c.key.document_id, c.quote) for claim in answer.claims for c in claim.citations]


def _document_text(version: Version) -> str:
    """O texto inteiro do documento, sem passar pela divisão em trechos."""
    blocks = version.document.blocks
    return "\0".join(
        plain(" ".join(block.text for block in blocks if repeated or not block.repeated))
        for repeated in (False, True)
    )


def _evidence(
    alternatives: Sequence[dict[str, Any]],
    ranked: Sequence[tuple[str, str]],
    material: Sequence[tuple[str, str]],
    sheets: Sheets,
    today: date,
) -> Evidence:
    def position(texts: Sequence[tuple[str, str]]) -> int | None:
        return next(
            (
                number
                for number, (document, text) in enumerate(texts, start=1)
                for alternative in alternatives
                if document == alternative["document"] and plain(alternative["quote"]) in plain(text)
            ),
            None,
        )

    place = position(ranked)
    old = [sheets.old_text(today, a["document"], a["quote"]) for a in alternatives]
    return Evidence(
        documents=tuple(dict.fromkeys(a["document"] for a in alternatives)),
        in_search=place is not None and place <= MEASURED_RESULTS,
        in_material=position(material) is not None,
        old_quote=old[0] if all(old) else None,
        position=place,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
