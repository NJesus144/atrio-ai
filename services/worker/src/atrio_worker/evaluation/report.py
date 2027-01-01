"""Relatório das perguntas do gabarito, em Markdown."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from fractions import Fraction
from typing import TYPE_CHECKING

from atrio_worker.ingestion.report import Row, section

if TYPE_CHECKING:
    from atrio_worker.evaluation.run import Evidence, Question

MINIMUM = Fraction(80, 100)
MINIMUM_LABEL = f"{float(MINIMUM):.0%}"
OLD_QUOTES = {
    "suspende": "cita um texto que está suspenso",
    "revoga": "cita um texto que foi revogado",
}
OLD_QUOTE = "cita um texto que foi substituído"
NOTICE = (
    "**O modelo é simulado.** Ele só copia linhas do material recebido, sem tentar responder. "
    "**A qualidade das respostas não foi medida.**"
)
LIMITS = (
    "A busca é só por palavras: não acha um trecho que diz o mesmo com outras palavras.",
    "O código confere se a citação existe no trecho, mas não se ela sustenta a frase.",
    "A opção de uma pergunta de esclarecimento é uma cópia curta do documento.",
    "Uma ficha ambígua impede a carga de todas.",
    "A mudança que altera só parte de um texto marcado tira o texto marcado inteiro.",
)


def write_report(questions: Sequence[Question]) -> str:
    failures = [failure for question in questions for failure in question.failures]
    measured = measured_questions(questions)
    denied = [question for question in questions if question.denied]
    exposed = sum(any(e.delivered or e.in_material for e in question.evidence) for question in denied)
    kinds = Counter(question.answer.value for question in questions)
    sections = [
        "# Relatório das perguntas do gabarito",
        NOTICE,
        f"Perguntas: {len(questions)}. Entram nas medidas: {len(measured)}, as que têm evidência que a "
        "pessoa deveria receber. As de acesso negado ficam fora: nelas, não achar a evidência é o certo.",
        section(
            "Falhas graves",
            ("Pergunta", "Falha", "Documento"),
            [(failure.question, failure.kind.value, failure.document) for failure in failures],
        ),
        section(
            "Acesso negado",
            ("Perguntas", "Com a evidência proibida na busca ou no material (deve ser zero)"),
            [(len(denied), exposed)],
        ),
        "As medidas são só informação e não fazem o comando falhar. "
        f"O mínimo de {MINIMUM_LABEL} está ao lado.",
        measures("Evidências nos 5 primeiros trechos da busca", measured, lambda e: e.in_search),
        measures("Evidências no material final, depois das regras atuais", measured, lambda e: e.in_material),
        section(
            "Perguntas em que faltou evidência",
            ("Pergunta", "Tipo", "Faltou na busca", "Faltou no material", "Observação"),
            _missing(measured),
        ),
        section("Respostas do modelo simulado, por tipo", ("Tipo", "Perguntas"), sorted(kinds.items())),
        "## Limites conhecidos\n\n" + "\n".join(f"- {limit}" for limit in LIMITS),
    ]
    return "\n\n".join(sections) + "\n"


def measured_questions(questions: Sequence[Question]) -> list[Question]:
    return [question for question in questions if question.evidence and not question.denied]


def mean_found(questions: Sequence[Question], has: Callable[[Evidence], bool]) -> Fraction:
    """A média das perguntas, exata: o arredondamento é só de quem mostra."""
    parts = [Fraction(sum(map(has, q.evidence)), len(q.evidence)) for q in questions]
    return sum(parts, Fraction(0)) / max(len(parts), 1)


def percent(value: Fraction) -> str:
    return f"{float(value):.1%}".replace(".", ",")


def measures(title: str, questions: Sequence[Question], has: Callable[[Evidence], bool]) -> str:
    groups = [("Geral", list(questions))]
    for label, name in (("Prédio", _building), ("Tipo", _category)):
        groups += [
            (f"{label}: {value}", [q for q in questions if name(q) == value])
            for value in sorted({name(q) for q in questions})
        ]
    header = (
        "Grupo",
        "Perguntas",
        "Parte das evidências (média)",
        "Com ao menos uma",
        "Com todas",
        "Mínimo",
    )
    rows: list[Row] = []
    # Só perguntas de acesso negado deixam o "Geral" vazio.
    for group, items in [(group, items) for group, items in groups if items]:
        found = [[has(evidence) for evidence in question.evidence] for question in items]
        mean = percent(mean_found(items, has))
        rows.append((group, len(items), mean, sum(map(any, found)), sum(map(all, found)), MINIMUM_LABEL))
    return section(title, header, rows)


def _building(question: Question) -> str:
    return question.building


def _category(question: Question) -> str:
    return question.category


def _missing(questions: Sequence[Question]) -> list[Row]:
    rows: list[Row] = []
    for question in questions:
        searched = [e for e in question.evidence if not e.in_search]
        material = [e for e in question.evidence if not e.in_material]
        if searched or material:
            notes = [
                f"o gabarito {OLD_QUOTES.get(e.old_quote, OLD_QUOTE)}: {_names([e])}"
                for e in material
                if e.old_quote
            ]
            rows.append(
                (question.id, question.category, _names(searched), _names(material), "; ".join(notes))
            )
    return rows


def _names(missing: Sequence[Evidence]) -> str:
    counted = Counter(" ou ".join(evidence.documents) for evidence in missing)
    names = [name if count == 1 else f"{name} ({count} evidências)" for name, count in counted.items()]
    return "; ".join(names) or "nada"
