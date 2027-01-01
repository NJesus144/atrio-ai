"""A folha de revisão da pessoa e a comparação das marcas dela com as notas. Não chama nenhum serviço."""

import hashlib
import json
import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from atrio_worker.config import Config, load_config
from atrio_worker.evaluation.answers import Answers
from atrio_worker.evaluation.grades import Record, grade_question
from atrio_worker.evaluation.judge import GRADES, Judge
from atrio_worker.evaluation.run import Case, load_cases
from atrio_worker.local import REPORTS
from atrio_worker.privacy import mask_personal_data
from atrio_worker.spending.calls import PaidCalls
from atrio_worker.spending.errors import StopRun

SIZE = 30
SHEET = "review.md"
MARKS = dict(zip(("correta e completa", "incompleta", "errada"), GRADES, strict=True))
_BOX = re.compile(rf"^- \[([ xX])\] ({'|'.join(MARKS)})\s*$", re.MULTILINE)
_ITEM = re.compile(r"^<!-- answer (\S+) ([0-9a-f]+) -->$", re.MULTILINE)
_LIST = re.compile(r"^<!-- sheet (\S+) -->$", re.MULTILINE)


def select_for_review(cases: Sequence[Case], size: int = SIZE) -> list[Case]:
    """Sempre a mesma escolha para as mesmas perguntas, sem olhar respostas nem notas."""
    waiting = sorted(cases, key=lambda case: hashlib.sha256(case.item["id"].encode()).hexdigest())
    order = list(waiting)
    chosen: list[Case] = []
    while waiting and len(chosen) < size:
        # Primeiro o tipo menos escolhido, depois o prédio.
        best = min(
            waiting,
            key=lambda case: (
                sum(other.item["category"] == case.item["category"] for other in chosen),
                sum(other.building == case.building for other in chosen),
            ),
        )
        waiting.remove(best)
        chosen.append(best)
    return [case for case in order if case in chosen]


def write_sheet(cases: Sequence[Case], records: Mapping[str, Record]) -> str:
    ids = ",".join(case.item["id"] for case in cases)
    parts = [
        f"<!-- sheet {ids} -->",
        "# Revisão das respostas",
        f"{len(cases)} respostas. Em cada uma, marque uma só nota, trocando `[ ]` por `[x]`. "
        "Numa recusa ou num pedido de esclarecimento, use `correta e completa` ou `errada`.",
    ]
    for number, case in enumerate(cases, start=1):
        item, record = case.item, records[case.item["id"]]
        delivered, citations = _delivered(record)
        parts += [
            f"## {number}. {item['id']}",
            f"<!-- answer {item['id']} {_digest(record)} -->",
            f"**Pergunta**, em {case.today:%d/%m/%Y}, de {item['asker']['perfil']} "
            f"({', '.join(item['asker']['predios'])})",
            _quoted([item["question"]]),
            "**Resposta esperada**",
            _quoted([item["expected_answer"]]),
            "**Resposta entregue**",
            _quoted(delivered),
            "**Citações**",
            _quoted(citations or ["Nenhuma."]),
            "**Sua nota**",
            "\n".join(f"- [ ] {label}" for label in MARKS),
        ]
    return "\n\n".join(parts) + "\n"


def main(arguments: Sequence[str], env: Mapping[str, str] = os.environ, reports: Path = REPORTS) -> int:
    if len(arguments) != 2 or arguments[0] not in ("sheet", "check") or not Path(arguments[1]).is_dir():
        print("Informe sheet ou check e a pasta do gabarito.", file=sys.stderr)
        return 2
    config = load_config(env)
    if config.environment != "local":
        print("Este comando só roda com ATRIO_ENVIRONMENT=local.", file=sys.stderr)
        return 2
    action, golden = arguments
    try:
        command = _make_sheet if action == "sheet" else _check_sheet
        return command(load_cases(Path(golden)), config, reports / SHEET)
    except StopRun as stop:
        print(stop, file=sys.stderr)
        return 2


def _read_records(cases: Sequence[Case], config: Config) -> dict[str, Record]:
    answers = Answers(config.data_folder)
    records = {case.item["id"]: answers.read(case.item["id"]) for case in cases}
    return {name: record for name, record in records.items() if record}


def _make_sheet(cases: Sequence[Case], config: Config, path: Path) -> int:
    if path.exists() and any(mark != " " for mark, _ in _BOX.findall(path.read_text(encoding="utf-8"))):
        raise StopRun(f"A folha já tem marcas e não foi trocada. Para gerar outra, mova {path}.")
    records = _read_records(cases, config)
    if not records:
        raise StopRun("Nenhuma resposta guardada. Rode atrio_worker.evaluation.answers antes.")
    if len({record["search"] for record in records.values()}) > 1:
        raise StopRun("As respostas guardadas vieram de buscas diferentes. Responda de novo.")
    chosen = select_for_review([case for case in cases if case.item["id"] in records])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(write_sheet(chosen, records), encoding="utf-8")
    print(f"Folha com {len(chosen)} respostas gravada em {path}")
    return 0


def _check_sheet(cases: Sequence[Case], config: Config, path: Path) -> int:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        raise StopRun(f"A folha não pode ser lida: {path}. Gere-a com a opção sheet.") from None
    listed = _LIST.search(text)
    if not listed:
        raise StopRun(f"A folha perdeu a lista das respostas: {path}.")
    records, by_id = _read_records(cases, config), {case.item["id"]: case for case in cases}
    # Cada parte vai de um item ao próximo.
    pieces = _ITEM.split(text)
    items = {name: (digest, body) for name, digest, body in zip(*[iter(pieces[1:])] * 3, strict=True)}
    marks: dict[str, str] = {}
    missing: list[str] = []
    changed: list[str] = []
    for name in listed[1].split(","):
        digest, body = items.get(name, ("", ""))
        marked = [MARKS[label] for mark, label in _BOX.findall(body) if mark != " "]
        if digest and (name not in records or name not in by_id or _digest(records[name]) != digest):
            changed.append(name)
        elif len(marked) != 1:
            missing.append(name)
        else:
            marks[name] = marked[0]
    if changed:
        raise StopRun(
            f"A resposta mudou depois da folha: {', '.join(changed)}. Gere outra folha e revise de novo."
        )
    if missing:
        raise StopRun(f"Folha incompleta. Marque uma só nota em: {', '.join(missing)}.")
    _compare(marks, by_id, records, PaidCalls(config))
    return 0


def _compare(
    marks: Mapping[str, str], cases: Mapping[str, Case], records: Mapping[str, Record], calls: PaidCalls
) -> None:
    judged: list[bool] = []
    coded: list[bool] = []
    different: list[str] = []
    unscored: list[str] = []
    for name, mark in marks.items():
        grade, _ = grade_question(cases[name], records[name], Judge(calls))
        if grade.correct is None:
            unscored.append(name)
            continue
        if grade.verdict:
            agrees, who = mark == grade.verdict.grade, f"a avaliadora deu {grade.verdict.grade}"
            judged.append(agrees)
        else:
            agrees = (mark == GRADES[0]) == grade.correct
            who = f"o código deu {'correta' if grade.correct else 'errada'}"
            coded.append(agrees)
        if not agrees:
            different.append(f"{name}: você marcou {mark} e {who}.")
    print(f"Com a avaliadora, vocês concordam em {sum(judged)} de {len(judged)}.")
    print(f"Nas conferidas só pelo código, há concordância em {sum(coded)} de {len(coded)}.")
    print("\n".join(["Divergem:", *different]) if different else "Nenhuma diverge.")
    if unscored:
        print(f"Sem nota da avaliadora, fora da conta: {', '.join(unscored)}.")


def _delivered(record: Record) -> tuple[list[str], list[str]]:
    """As linhas da resposta e das citações."""
    answer = record["answer"]
    if not answer["claims"]:
        return [answer["text"]], []
    lines: list[str] = []
    citations: list[str] = []
    for claim in answer["claims"]:
        numbers = ""
        for citation in claim["citations"]:
            pages = ", ".join(map(str, citation["pages"]))
            citations.append(
                f"[{len(citations) + 1}] {citation['title']}, página {pages}: “{citation['quote']}”"
            )
            numbers += f" [{len(citations)}]"
        lines.append(f"{claim['text']}{numbers}")
        if claim["warning"]:
            lines.append(f"Aviso: {claim['warning']}")
    return lines, citations


def _quoted(lines: Sequence[str]) -> str:
    # Uma linha por item, com ">": texto de documento não consegue imitar uma caixa de marcar.
    return "\n>\n".join(f"> {mask_personal_data(' '.join(line.split()))}" for line in lines)


def _digest(record: Record) -> str:
    return hashlib.sha256(json.dumps(record["answer"], sort_keys=True).encode()).hexdigest()[:16]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
