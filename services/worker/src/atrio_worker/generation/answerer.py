"""Responde uma pergunta com o material permitido e confere tudo de novo antes de entregar."""

from collections.abc import Callable, Mapping
from dataclasses import replace
from datetime import date
from time import monotonic
from typing import Any
from uuid import uuid4

from atrio_worker.config import Config
from atrio_worker.generation.answer import (
    Answer,
    AnswerKind,
    InvalidReply,
    ReplyError,
    check_reply,
    fixed_answer,
)
from atrio_worker.generation.model import Model, ModelRequest
from atrio_worker.generation.request import INSTRUCTIONS, retry_instructions, select_passages, write_content
from atrio_worker.ingestion.library import Library
from atrio_worker.logging import log_event
from atrio_worker.retrieval.material import CurrentRules, Passage
from atrio_worker.retrieval.rules import Rules
from atrio_worker.retrieval.search import Found
from atrio_worker.spending.errors import ServiceFailed, StopRun


class Answerer:
    def __init__(
        self,
        library: Library,
        load_rules: Callable[[], Rules],
        building_names: Mapping[str, str],
        model: Model,
        config: Config,
        on_reply: Callable[[ReplyError | None], None] = lambda _: None,
    ) -> None:
        self._library = library
        # Lidas a cada conferência: uma mudança pode ser confirmada enquanto o modelo responde.
        self._load_rules = load_rules
        self._building_names = building_names
        self._model = model
        self._config = config
        # Recebe o erro de cada tentativa, ou None se a resposta passou.
        self._on_reply = on_reply

    def answer(self, person: dict[str, Any], today: date, found: Found) -> Answer:
        start, trace_id = monotonic(), str(uuid4())
        answer = self._answer(person, today, found, trace_id)
        _log(trace_id, "answer", start, "SEM_RESPOSTA_SEGURA" if answer.kind == AnswerKind.FAILURE else None)
        return answer

    def _answer(self, person: dict[str, Any], today: date, found: Found, trace_id: str) -> Answer:
        material = self._material(person, today, found)
        if not material:
            return fixed_answer(AnswerKind.NOT_FOUND)
        passages = select_passages(found.question, today, material, self._config.max_material_chars)
        if len(passages) < len(material):
            _log(trace_id, "material", monotonic(), "MATERIAL_CORTADO")
        if not passages:
            return fixed_answer(AnswerKind.FAILURE)
        content = write_content(found.question, today, passages)
        request = ModelRequest(INSTRUCTIONS, content, self._config.max_answer_chars)
        for _ in range(self._config.max_model_calls):
            reply = self._ask(request, passages, trace_id)
            # Também antes da nova tentativa: ela enviaria o mesmo material outra vez.
            if self._material(person, today, found) != material:
                readable = all(self._library.read(person, today, passage.key) for passage in material)
                return fixed_answer(AnswerKind.FAILURE if readable else AnswerKind.NOT_FOUND)
            if isinstance(reply, Answer):
                return reply
            if reply != ReplyError.MODEL_FAILED:
                request = replace(request, instructions=retry_instructions(reply))
        return fixed_answer(AnswerKind.FAILURE)

    def _material(self, person: dict[str, Any], today: date, found: Found) -> tuple[Passage, ...]:
        return CurrentRules(self._library, self._load_rules()).build(person, today, found.chunks)

    def _ask(
        self, request: ModelRequest, passages: tuple[Passage, ...], trace_id: str
    ) -> Answer | ReplyError:
        start = monotonic()
        error = None
        try:
            raw = self._model.reply(request)
            reply = check_reply(raw, passages, request.max_reply_chars, self._building_names)
        except InvalidReply as invalid:
            reply = error = invalid.code
        except StopRun:
            raise
        except ServiceFailed:
            # Não é resposta ruim: não gasta a outra tentativa.
            _log(trace_id, "model_reply", start, "SERVICO_FALHOU")
            raise
        except Exception:
            # A mensagem original pode trazer parte do pedido.
            reply = error = ReplyError.MODEL_FAILED
        _log(trace_id, "model_reply", start, error)
        self._on_reply(error)
        return reply


def _log(trace_id: str, stage: str, start: float, error_code: str | None) -> None:
    event: dict[str, Any] = {
        "trace_id": trace_id,
        "stage": stage,
        "result": "error" if error_code else "ok",
        "duration_ms": round((monotonic() - start) * 1000),
    }
    log_event({**event, "error_code": error_code} if error_code else event)
