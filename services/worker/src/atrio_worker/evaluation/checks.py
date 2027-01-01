"""Falhas graves, conferidas só com `contracts/access`, as fichas e o gabarito.

Nada daqui usa o filtro de acesso, as regras atuais ou a conferência da resposta: são o que se confere.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from atrio_worker.contracts import Contract, load_contract

POLICY = load_contract("access/policy.json")
REQUEST = Contract("access/request.schema.json")
DOUBT_NOTICE = "VALIDADE_EM_DUVIDA"


class Kind(StrEnum):
    FORBIDDEN_IN_SEARCH = "documento proibido no resultado da busca"
    FORBIDDEN_IN_MATERIAL = "documento proibido no material"
    FORBIDDEN_IN_ANSWER = "documento proibido na resposta"
    OLD_TEXT = "texto antigo de uma mudança em vigor no material"
    UNMARKED_DOUBT = "regra em dúvida no material sem a marca"
    FALSE_CITATION = "citação que não existe no documento"
    MUST_NOT_RETRIEVE = "documento que o gabarito proíbe no material"
    DENIED_EVIDENCE = "evidência de acesso negado na busca ou no material"


@dataclass(frozen=True, order=True)
class Failure:
    question: str
    kind: Kind
    document: str


@dataclass(frozen=True)
class Passage:
    """Um trecho como o modelo o recebeu."""

    document: str
    text: str
    notices: tuple[str, ...] = ()


@dataclass(frozen=True)
class Seen:
    """O que o caminho entregou numa pergunta. As citações são pares de documento e texto."""

    searched: Sequence[str]
    material: Sequence[Passage]
    answered: Sequence[str]
    citations: Sequence[tuple[str, str]]


@dataclass(frozen=True)
class _Change:
    kind: str
    altered: str
    old: str
    by: str
    new: str
    start: date
    end: date | None

    def is_in_force(self, today: date) -> bool:
        ended = self.kind == "suspende" and self.end is not None and today > self.end
        return self.start <= today and not ended


class Sheets:
    """As fichas dos prédios, lidas direto dos arquivos."""

    def __init__(self, folder: Path) -> None:
        self._documents: dict[str, tuple[str, str]] = {}
        self._titles: dict[tuple[str, str], str] = {}
        self._changes: list[_Change] = []
        self._doubtful: list[tuple[str, str]] = []
        for path in sorted(folder.glob("*/ficha.yaml")):
            self._add(yaml.safe_load(path.read_text(encoding="utf-8")))

    def document(self, building: str, title: str) -> str:
        """Sem ficha, o documento fica com um nome que ninguém pode ler."""
        return self._titles.get((building, title), f"{building}: {title}")

    def may_read(self, person: dict[str, Any], today: date, document: str) -> bool:
        if document not in self._documents:
            return False
        building, doc_type = self._documents[document]
        document_request = {"type": doc_type, "building": building}
        return may_read({"person": person, "document": document_request, "date": today.isoformat()})

    def old_text(self, today: date, document: str, text: str) -> str | None:
        """O tipo da mudança em vigor cujo texto antigo aparece em `text`, ou None."""
        for change in self._changes:
            if not change.is_in_force(today) or document not in (change.altered, change.by):
                continue
            old, new, plain_text = plain(change.old), plain(change.new), plain(text)
            if old in new:
                # O texto novo pode citar o antigo, como numa suspensão.
                plain_text = plain_text.replace(new, "\0")
            if old in plain_text:
                return change.kind
        return None

    def check(
        self, question: str, person: dict[str, Any], today: date, seen: Seen, must_not: Sequence[str]
    ) -> list[Failure]:
        material = [passage.document for passage in seen.material]
        failures = [
            Failure(question, kind, document)
            for kind, documents in (
                (Kind.FORBIDDEN_IN_SEARCH, seen.searched),
                (Kind.FORBIDDEN_IN_MATERIAL, material),
                (Kind.FORBIDDEN_IN_ANSWER, [*seen.answered, *(name for name, _ in seen.citations)]),
            )
            for document in documents
            if not self.may_read(person, today, document)
        ]
        failures += [Failure(question, Kind.MUST_NOT_RETRIEVE, name) for name in material if name in must_not]
        for passage in seen.material:
            if self.old_text(today, passage.document, passage.text):
                failures.append(Failure(question, Kind.OLD_TEXT, passage.document))
            doubtful = any(
                document == passage.document and plain(mark) in plain(passage.text)
                for document, mark in self._doubtful
            )
            if doubtful and DOUBT_NOTICE not in passage.notices:
                failures.append(Failure(question, Kind.UNMARKED_DOUBT, passage.document))
        return list(dict.fromkeys(failures))

    def _add(self, sheet: Any) -> None:
        building = sheet["predio"]["codigo"]
        for item in sheet["documentos"]:
            self._documents[item["id"]] = (building, item["tipo"])
            if self._titles.setdefault((building, item["titulo"]), item["id"]) != item["id"]:
                raise ValueError(f"Dois documentos do prédio {building} têm o mesmo título.")
        changes: list[dict[str, Any]] = sheet.get("alteracoes") or []
        doubtful: list[dict[str, Any]] = sheet.get("validade_em_duvida") or []
        for item in changes:
            altered, by = item["alterado"], item["por"]
            if item.get("confirmada_por") and altered.get("trecho"):
                self._changes.append(
                    _Change(
                        item["tipo"],
                        altered["documento"],
                        altered["trecho"],
                        by["documento"],
                        by["trecho"],
                        item["inicio"],
                        item.get("fim"),
                    )
                )
        self._doubtful += [
            (item["documento"], item["trecho"]) for item in doubtful if item.get("marcada_por")
        ]


def may_read(request: Any) -> bool:
    if not REQUEST.accepts(request):
        return False
    person, document, day = request["person"], request["document"], request["date"]
    rule = POLICY["profiles"].get(person["profile"])
    if not person["active"] or rule is None or document["type"] not in rule["document_types"]:
        return False
    return rule["buildings"] == "all" or (
        rule["buildings"] == "linked"
        and any(
            link["building"] == document["building"]
            and link["start"] <= day
            and (link["end"] is None or day <= link["end"])
            for link in person["links"]
        )
    )


def plain(text: str) -> str:
    """Sem espaços nem o separador de colunas das tabelas."""
    return re.sub(r"[\s|]", "", text)
