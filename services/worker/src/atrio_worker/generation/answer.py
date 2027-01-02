"""Confere o que o modelo devolveu e monta a resposta. O que não passa aqui não é entregue."""

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from jsonschema import Draft202012Validator

from atrio_worker.ingestion.store import DocumentKey
from atrio_worker.privacy import MARKERS
from atrio_worker.retrieval.material import LABELS, NoticeKind, Passage


class AnswerKind(StrEnum):
    ANSWER = "RESPOSTA"
    CLARIFICATION = "ESCLARECIMENTO"
    NOT_FOUND = "NAO_ENCONTRADO"
    CANNOT_CONFIRM = "NAO_CONFIRMADO"
    PAST_RULE = "REGRA_ANTIGA"
    FAILURE = "FALHA"


MESSAGES = {
    AnswerKind.NOT_FOUND: "Não encontrei essa informação nos documentos que você pode consultar.",
    AnswerKind.CANNOT_CONFIRM: (
        "Não consigo confirmar a regra atual com os documentos que você pode consultar. "
        "Confirme com a administradora."
    ),
    AnswerKind.PAST_RULE: "Por enquanto, consulto só as regras atuais.",
    AnswerKind.FAILURE: "Não consegui montar uma resposta segura agora. Tente de novo.",
}
DOUBT_WARNING = "A validade desta regra está em dúvida. Confirme com a administradora."
TOPIC_QUESTION = "Sobre qual destes assuntos você quer saber: {options}?"
BUILDING_QUESTION = "De qual prédio você quer saber: {options}?"


class ReplyError(StrEnum):
    MODEL_FAILED = "MODELO_FALHOU"
    TOO_LONG = "RESPOSTA_GRANDE_DEMAIS"
    FORMAT = "FORMATO_INVALIDO"
    QUOTE = "CITACAO_INVALIDA"
    LINK = "LINK_OU_HTML"
    CLARIFICATION = "ESCLARECIMENTO_INVALIDO"


class InvalidReply(Exception):
    def __init__(self, code: ReplyError) -> None:
        super().__init__(code.value)
        self.code = code


@dataclass(frozen=True)
class Citation:
    key: DocumentKey
    title: str
    pages: tuple[int, ...]
    quote: str


@dataclass(frozen=True)
class Claim:
    text: str
    citations: tuple[Citation, ...]
    warning: str | None = None


@dataclass(frozen=True)
class Answer:
    kind: AnswerKind
    # None só em RESPOSTA, que traz as afirmações.
    text: str | None = None
    claims: tuple[Claim, ...] = ()
    # Todos os que o modelo recebeu, citados ou não.
    documents: tuple[DocumentKey, ...] = ()


def fixed_answer(kind: AnswerKind, documents: tuple[DocumentKey, ...] = ()) -> Answer:
    return Answer(kind, MESSAGES[kind], documents=documents)


def _form(kind: AnswerKind, **properties: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["kind", *properties],
        "properties": {"kind": {"const": kind.value}, **properties},
    }


def _list_of(*, minimum: int = 1, **properties: Any) -> dict[str, Any]:
    item = {
        "type": "object",
        "additionalProperties": False,
        "required": [*properties],
        "properties": properties,
    }
    return {"type": "array", "minItems": minimum, "items": item}


MAX_TOPICS = 4
MAX_TOPIC_WORDS = 5
_ARTICLE = re.compile(r"^(?:as?|os?|uma?) ", re.IGNORECASE)
_TEXT = {"type": "string", "pattern": r"\w"}
_QUOTE: dict[str, Any] = {"passage": {"type": "integer"}, "quote": _TEXT}
_reply = Draft202012Validator(
    {
        "oneOf": [
            _form(
                AnswerKind.ANSWER,
                claims=_list_of(text=_TEXT, citations=_list_of(**_QUOTE)),
            ),
            _form(
                AnswerKind.CLARIFICATION, options={**_list_of(minimum=2, **_QUOTE), "maxItems": MAX_TOPICS}
            ),
            _form(AnswerKind.CLARIFICATION, between_buildings={"const": True}),
            _form(AnswerKind.NOT_FOUND),
            _form(AnswerKind.CANNOT_CONFIRM),
            _form(AnswerKind.PAST_RULE),
        ]
    }
)

MIN_QUOTE_WORDS = 3
# "p.ex." não é endereço de site.
_LINK_OR_HTML = re.compile(
    r"<[/!?a-z]|&#?\w+;|\]\(|//|www\.|\b(?:mailto|javascript):|\w\.(?!ex\b)[a-z]{2,}", re.IGNORECASE
)
# As marcas de `LABELS`, com qualquer data.
_LABEL = re.compile(
    "|".join(re.sub(r"\\{.*?\\}", r"\\d{2}/\\d{2}/\\d{4}", re.escape(label)) for label in LABELS.values())
)
_PERSONAL_MARKER = re.compile("|".join(map(re.escape, MARKERS.values())))


def check_reply(
    raw: str, passages: Sequence[Passage], max_chars: int, building_names: Mapping[str, str]
) -> Answer:
    """Lança `InvalidReply` se qualquer parte não puder ser conferida: nada é aproveitado."""
    reply = _parse(raw, max_chars)
    kind = AnswerKind(reply["kind"])
    documents = tuple(dict.fromkeys(passage.key for passage in passages))
    if kind == AnswerKind.CLARIFICATION:
        question = (
            _between_topics(reply["options"], passages)
            if "options" in reply
            else _between_buildings(passages, building_names)
        )
        return Answer(kind, question, documents=documents)
    unconfirmed = {passage.id for passage in passages if _has(passage, NoticeKind.UNCONFIRMED)}
    if kind == AnswerKind.NOT_FOUND and unconfirmed:
        # A resposta pode ser justamente o texto que saiu do trecho.
        kind = AnswerKind.CANNOT_CONFIRM
    if kind != AnswerKind.ANSWER:
        return fixed_answer(kind, documents)
    numbered = dict(enumerate(passages, start=1))
    doubtful = _doubtful(passages)
    claims: list[Claim] = []
    cited: set[str] = set()
    for item in reply["claims"]:
        text = _plain(item["text"])
        sources = [(numbered.get(c["passage"]), c["quote"]) for c in item["citations"]]
        citations = tuple(_citation(passage, quote) for passage, quote in sources)
        ids = {passage.id for passage, _ in sources if passage}
        claims.append(Claim(text, citations, DOUBT_WARNING if ids & doubtful else None))
        cited |= ids
    if cited & unconfirmed:
        return fixed_answer(AnswerKind.CANNOT_CONFIRM, documents)
    return Answer(kind, claims=tuple(claims), documents=documents)


def _parse(raw: str, max_chars: int) -> dict[str, Any]:
    if len(raw) > max_chars:
        raise InvalidReply(ReplyError.TOO_LONG)
    try:
        reply: Any = json.loads(raw)
        valid = _reply.is_valid(reply)  # pyright: ignore[reportUnknownMemberType]
    except (ValueError, RecursionError):
        valid = False
    if not valid:
        raise InvalidReply(ReplyError.FORMAT)
    return reply  # pyright: ignore[reportPossiblyUnboundVariable]


def _has(passage: Passage, kind: NoticeKind) -> bool:
    return any(notice.kind == kind for notice in passage.notices)


def _doubtful(passages: Sequence[Passage]) -> set[str]:
    """Os trechos com a regra em dúvida e os que deram origem à dúvida."""
    found = {passage.id for passage in passages if _has(passage, NoticeKind.DOUBTFUL)}
    notices = [notice for passage in passages for notice in passage.notices]
    return found | {n.source for n in notices if n.kind == NoticeKind.DOUBTFUL and n.source}


def _plain(text: str) -> str:
    text = " ".join(text.split())
    # Um caractere invisível pode esconder um link.
    if not text.isprintable() or _LINK_OR_HTML.search(text):
        raise InvalidReply(ReplyError.LINK)
    return text


def _citation(passage: Passage | None, quote: str) -> Citation:
    quote = " ".join(quote.split())
    words = re.findall(r"\w+", _PERSONAL_MARKER.sub(" ", quote))
    if passage is None or len(words) < MIN_QUOTE_WORDS or not _is_quoted(quote, passage.text):
        raise InvalidReply(ReplyError.QUOTE)
    if _LINK_OR_HTML.search(quote):
        raise InvalidReply(ReplyError.LINK)
    return Citation(passage.key, passage.title, passage.pages, quote)


def _is_quoted(quote: str, text: str) -> bool:
    # Sem cortar palavra nem número: "multa de 2" não está em "multa de 20" nem em "multa de 2,5".
    whole = re.compile(r"(?<!\w)(?<!\d[.,])" + re.escape(quote) + r"(?![\w%]|[.,]\d)")
    return any(whole.search(" ".join(part.split())) for part in _LABEL.split(text))


def _between_topics(options: Sequence[dict[str, Any]], passages: Sequence[Passage]) -> str:
    numbered = dict(enumerate(passages, start=1))
    topics: dict[str, str] = {}
    for option in options:
        passage, topic = numbered.get(option["passage"]), " ".join(option["quote"].split())
        if passage is None or not _is_quoted(topic, passage.text):
            raise InvalidReply(ReplyError.QUOTE)
        # Só letras: um número seria um fato sem fonte, e um ponto deixaria entrar outra frase.
        if len(topic.split()) > MAX_TOPIC_WORDS or not all(c.isalpha() or c in " ,/-" for c in topic):
            raise InvalidReply(ReplyError.CLARIFICATION)
        topic = _ARTICLE.sub("", topic)
        topics[topic.casefold()] = f"“{topic}”"
    return _question(TOPIC_QUESTION, list(topics.values()))


def _between_buildings(passages: Sequence[Passage], building_names: Mapping[str, str]) -> str:
    codes = dict.fromkeys(passage.key.building for passage in passages)
    return _question(BUILDING_QUESTION, [building_names.get(code, code) for code in codes])


def _question(question: str, options: Sequence[str]) -> str:
    if len(options) < 2:
        raise InvalidReply(ReplyError.CLARIFICATION)
    return question.format(options=f"{', '.join(options[:-1])} ou {options[-1]}")
