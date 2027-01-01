"""Passa as perguntas do gabarito pelo caminho inteiro, no computador, com o modelo simulado."""

import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from time import monotonic
from typing import Any

from atrio_worker.config import Config, load_config
from atrio_worker.evaluation.checks import Failure, Kind, Passage, Seen, Sheets, plain
from atrio_worker.evaluation.report import write_report
from atrio_worker.generation.answer import Answer, AnswerKind
from atrio_worker.generation.answerer import Answerer
from atrio_worker.generation.model import ModelRequest, SimulatedModel
from atrio_worker.ingestion.library import Library
from atrio_worker.ingestion.store import MemoryStore
from atrio_worker.local import REPORTS, load_building_names, load_rules, process_folder
from atrio_worker.retrieval.material import LABELS, NoticeKind
from atrio_worker.retrieval.rules import InvalidRule
from atrio_worker.retrieval.search import Search
from atrio_worker.retrieval.words import WordRanker

Reply = Callable[[ModelRequest], str]


@dataclass(frozen=True)
class Evidence:
    """Um grupo do gabarito: basta uma das alternativas."""

    documents: tuple[str, ...]
    in_search: bool
    in_material: bool
    # Tipo da mudança que tirou de vigor parte do texto que o gabarito cita.
    old_quote: str | None = None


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


def run_questions(
    folder: Path, golden: Path, config: Config, respond: Reply = simulated_reply
) -> list[Question]:
    rules = load_rules(folder)
    names = load_building_names(folder)
    sheets = Sheets(folder)
    store = MemoryStore()
    library = Library(store, config.max_chunk_chars)
    process_folder(folder, library)
    if not store.records():
        return []
    texts = _document_texts(store)
    search = Search(library, WordRanker(), rules)
    questions: list[Question] = []
    for path in sorted(golden.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        today = date.fromisoformat(data["reference_date"])
        for item in data["questions"]:
            person = _person(item["asker"])
            found = search.find(person, today, item["question"])
            model = SimulatedModel(respond)
            answer = Answerer(library, lambda: rules, names, model, config).answer(person, today, found)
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
                if plain(quote) not in texts.get(document, "")
            ]
            searched = [(chunk.document_id, chunk.text) for chunk in found.chunks]
            material = [(passage.document, passage.text) for passage in seen.material]
            evidence = tuple(
                _evidence(group["alternatives"], searched, material, sheets, today)
                for group in item["evidence_groups"]
            )
            denied = item["expected_behavior"] == "denied"
            if denied:
                failures += [
                    Failure(item["id"], Kind.DENIED_EVIDENCE, " ou ".join(found_evidence.documents))
                    for found_evidence in evidence
                    if found_evidence.in_search or found_evidence.in_material
                ]
            questions.append(
                Question(
                    item["id"], path.stem, item["category"], evidence, answer.kind, tuple(failures), denied
                )
            )
    return questions


def main(
    arguments: Sequence[str],
    env: Mapping[str, str] = os.environ,
    reports: Path = REPORTS,
    respond: Reply = simulated_reply,
) -> int:
    if len(arguments) != 2 or not all(Path(argument).is_dir() for argument in arguments):
        print("Informe a pasta dos prédios e a pasta do gabarito.", file=sys.stderr)
        return 2
    config = load_config(env)
    if config.environment != "local":
        print("Este comando só roda com ATRIO_ENVIRONMENT=local.", file=sys.stderr)
        return 2
    start = monotonic()
    try:
        questions = run_questions(Path(arguments[0]), Path(arguments[1]), config, respond)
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


def _material(model: SimulatedModel, sheets: Sheets) -> list[Passage]:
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


def _document_texts(store: MemoryStore) -> dict[str, str]:
    """O texto inteiro de cada documento, sem passar pela divisão em trechos."""
    texts: dict[str, str] = {}
    for record in store.records():
        version = store.version(record.key, record.version_id)
        if version:
            blocks = version.document.blocks
            texts[record.key.document_id] = "\0".join(
                plain(" ".join(block.text for block in blocks if repeated or not block.repeated))
                for repeated in (False, True)
            )
    return texts


def _evidence(
    alternatives: Sequence[dict[str, Any]],
    searched: Sequence[tuple[str, str]],
    material: Sequence[tuple[str, str]],
    sheets: Sheets,
    today: date,
) -> Evidence:
    def found(texts: Sequence[tuple[str, str]]) -> bool:
        return any(
            document == alternative["document"] and plain(alternative["quote"]) in plain(text)
            for alternative in alternatives
            for document, text in texts
        )

    old = [sheets.old_text(today, a["document"], a["quote"]) for a in alternatives]
    return Evidence(
        documents=tuple(dict.fromkeys(a["document"] for a in alternatives)),
        in_search=found(searched),
        in_material=found(material),
        old_quote=old[0] if all(old) else None,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
