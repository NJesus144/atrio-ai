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
from atrio_worker.ingestion.store import MemoryStore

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
    results = process_folder(folder, Library(MemoryStore(), config.max_chunk_chars))
    if not results:
        print("Nenhum documento encontrado.", file=sys.stderr)
        return 2
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / "ingestion.md"
    report.write_text(write_report(results, ignored_files(folder)), encoding="utf-8")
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
