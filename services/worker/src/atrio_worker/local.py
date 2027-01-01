"""Processa uma pasta de prédios no computador, sem nuvem, e grava o relatório.

A ficha de cada prédio faz o papel da pessoa que confirma prédio, tipo e data.
"""

import os
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from atrio_worker.config import load_config
from atrio_worker.ingestion.library import Library, Result, Submission
from atrio_worker.ingestion.report import write_report
from atrio_worker.ingestion.store import DocumentKey, MemoryStore
from atrio_worker.retrieval.rules import Change, ChangeKind, DoubtfulRule, InvalidRule, Mark, Rules

# Fora do git: ver .gitignore.
REPORTS = Path(__file__).resolve().parents[4] / "reports"


@dataclass(frozen=True)
class _Entry:
    """Um documento da ficha, ou um PDF da pasta que a ficha não cita."""

    building: str | None
    document_id: str | None
    doc_type: str | None = None
    title: str | None = None
    confirmed: date | None = None
    files: tuple[Path, ...] = ()


def process_folder(folder: Path, library: Library) -> list[Result]:
    entries = [
        entry for building in sorted(folder.iterdir()) if building.is_dir() for entry in _entries(building)
    ]
    names = Counter((entry.building, entry.document_id) for entry in entries)
    results: list[Result] = []
    for entry in entries:
        name = (entry.building, entry.document_id)
        content = _content(entry.files[0]) if len(entry.files) == 1 else None
        repeated = names[name] > 1 or len(entry.files) > 1
        submission = Submission(*name, entry.doc_type, entry.title, entry.confirmed, content, repeated)
        results.append(library.publish(submission))
    return results


def load_rules(folder: Path) -> Rules:
    """Lança `InvalidRule` se um item confirmado está incompleto: sem ele, a regra antiga pareceria atual."""
    changes: list[Change] = []
    doubtful: list[DoubtfulRule] = []
    for building in sorted(path for path in folder.iterdir() if path.is_dir()):
        sheet = _sheet(building / "ficha.yaml")
        code = _text(_mapping(sheet.get("predio")).get("codigo"))
        if code is None:
            # Sem prédio confirmado, nenhum documento dele é liberado.
            continue
        changes += [
            _change(code, item) for item in _items(sheet, "alteracoes") if _text(item.get("confirmada_por"))
        ]
        for item in _items(sheet, "validade_em_duvida"):
            if _text(item.get("marcada_por")):
                origin = _mark(code, item["origem"]) if item.get("origem") else None
                doubtful.append(DoubtfulRule(_mark(code, item), origin))
    return Rules(tuple(changes), tuple(doubtful))


def load_building_names(folder: Path) -> dict[str, str]:
    """O nome por extenso de cada prédio, pelo código."""
    buildings = [
        _mapping(_sheet(path / "ficha.yaml").get("predio"))
        for path in sorted(folder.iterdir())
        if path.is_dir()
    ]
    names = [(_text(building.get("codigo")), _text(building.get("nome"))) for building in buildings]
    return {code: name for code, name in names if code and name}


def lost_marks(rules: Rules, results: Sequence[Result]) -> list[tuple[DocumentKey, str]]:
    versions = {result.record.key: result.version for result in results if result.record and result.version}
    return [(mark.key, mark.text) for mark in rules.lost(versions)]


def ignored_files(folder: Path) -> list[str]:
    """O que não é PDF na pasta `pdfs`, e o PDF que está fora dela."""
    buildings = [path for path in folder.iterdir() if path.is_dir()]
    misplaced = [path for place in (folder, *buildings) for path in place.iterdir() if _is_pdf(path)]
    others = [path for place in buildings for path in (place / "pdfs").glob("*") if not _is_pdf(path)]
    return sorted(path.relative_to(folder).as_posix() for path in misplaced + others)


def main(arguments: Sequence[str], env: Mapping[str, str] = os.environ, reports: Path = REPORTS) -> int:
    if len(arguments) != 1 or not Path(arguments[0]).is_dir():
        print("Informe a pasta dos prédios.", file=sys.stderr)
        return 2
    config = load_config(env)
    if config.environment != "local":
        print("Este comando só roda com ATRIO_ENVIRONMENT=local.", file=sys.stderr)
        return 2
    folder = Path(arguments[0])
    try:
        rules = load_rules(folder)
    except InvalidRule as error:
        print(f"A ficha tem uma mudança ou dúvida incompleta ou ambígua: {error}", file=sys.stderr)
        return 2
    results = process_folder(folder, Library(MemoryStore(), config.max_chunk_chars))
    if not results:
        print("Nenhum documento encontrado.", file=sys.stderr)
        return 2
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / "ingestion.md"
    text = write_report(results, ignored_files(folder), lost_marks(rules, results))
    report.write_text(text, encoding="utf-8")
    print(f"Relatório gravado em {report}")
    return 0


def _entries(building: Path) -> list[_Entry]:
    # "um.pdf" e "um.PDF" têm o mesmo nome.
    files: dict[str, tuple[Path, ...]] = {}
    for path in sorted((building / "pdfs").glob("*")):
        if _is_pdf(path):
            files[path.stem] = (*files.get(path.stem, ()), path)
    sheet = _sheet(building / "ficha.yaml")
    code = _text(_mapping(sheet.get("predio")).get("codigo"))
    listed: Any = sheet.get("documentos")
    entries: list[_Entry] = []
    for item in map(_mapping, listed if isinstance(listed, list) else []):  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        document_id, confirmed = _text(item.get("id")), item.get("data")
        entries.append(
            _Entry(
                code,
                document_id,
                _text(item.get("tipo")),
                _text(item.get("titulo")),
                confirmed if type(confirmed) is date else None,
                files.get(document_id or "", ()),
            )
        )
    cited = {entry.document_id for entry in entries}
    return entries + [_Entry(code, name, files=paths) for name, paths in files.items() if name not in cited]


def _items(sheet: dict[str, Any], name: str) -> list[dict[str, Any]]:
    listed: Any = sheet.get(name) or []
    if not isinstance(listed, list) or not all(isinstance(item, dict) for item in listed):  # pyright: ignore[reportUnknownVariableType]
        raise InvalidRule(name)
    return listed  # pyright: ignore[reportUnknownVariableType]


def _change(building: str, item: dict[str, Any]) -> Change:
    name, kind, altered = _text(item.get("id")), item.get("tipo"), _mapping(item.get("alterado"))
    start, end, replaces = item.get("inicio"), item.get("fim"), item.get("substitui_alteracao")
    if name is None or kind not in list(ChangeKind) or type(start) is not date:
        raise InvalidRule(name or "sem id")
    if (end is not None and type(end) is not date) or (replaces is not None and _text(replaces) is None):
        raise InvalidRule(name)
    old = _mark(building, altered) if altered.get("trecho") else None
    return Change(name, ChangeKind(kind), old, _mark(building, item.get("por")), start, end, replaces)


def _mark(building: str, value: Any) -> Mark:
    item = _mapping(value)
    document, text = _text(item.get("documento")), _text(item.get("trecho"))
    if document is None or text is None:
        raise InvalidRule(document or "sem documento")
    return Mark(DocumentKey(building, document), text)


def _sheet(path: Path) -> dict[str, Any]:
    try:
        return _mapping(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, yaml.YAMLError):
        # Sem ficha legível, ninguém confirmou o prédio: os PDFs ficam bloqueados.
        return {}


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}  # pyright: ignore[reportUnknownVariableType]


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _is_pdf(path: Path) -> bool:
    return path.suffix.lower() == ".pdf" and path.is_file()


def _content(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except OSError:
        return None


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
