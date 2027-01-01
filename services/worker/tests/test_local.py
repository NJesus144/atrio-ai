import json
from collections import Counter
from dataclasses import replace
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import pytest
import yaml
from shared_reading import read_once
from test_ingestion import image, lines, make_pdf, table

from atrio_worker.contracts import load_contract
from atrio_worker.ingestion import Doubt, NotTable, Refusal, RefusedTable, SkipReason
from atrio_worker.ingestion.library import Library, Reason, Result, Status
from atrio_worker.ingestion.report import LABELS, write_report
from atrio_worker.ingestion.store import DocumentKey, MemoryStore
from atrio_worker.local import REPORTS, ignored_files, load_building_names, main, process_folder
from atrio_worker.privacy import find_personal_data

ROOT = Path(__file__).resolve().parents[3]
BUILDINGS = ROOT / "corpus" / "predios"
LOCAL = {"ATRIO_ENVIRONMENT": "local"}


def add_building(
    folder: Path, code: str | None, documents: list[dict[str, Any]] | None, files: dict[str, bytes]
) -> None:
    pdfs = folder / f"pasta-{code}" / "pdfs"
    pdfs.mkdir(parents=True)
    for name, content in files.items():
        (pdfs / f"{name}.pdf").write_bytes(content)
    if documents is not None:
        sheet = {"predio": {"codigo": code}, "documentos": documents}
        (pdfs.parent / "ficha.yaml").write_text(yaml.safe_dump(sheet), encoding="utf-8")


def entry(name: str, doc_type: str | None = "ata", **changes: Any) -> dict[str, Any]:
    return {"id": name, "tipo": doc_type, "titulo": "Ata", "data": date(2026, 1, 2), **changes}


def run(folder: Path) -> dict[str | None, Result]:
    results = process_folder(folder, Library(MemoryStore(), 2000))
    return {result.document_id: result for result in results}


def test_the_corpus_is_published_masked_and_unchanged_on_the_second_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    store = MemoryStore()
    library = Library(store, 2000, read_once)
    results = process_folder(BUILDINGS, library)
    assert Counter(result.status for result in results) == {Status.PUBLISHED: 50}
    report = write_report(results)
    assert "| Documentos liberados | 50 |" in report

    before = store.backup()
    again = process_folder(BUILDINGS, library)
    assert Counter(result.status for result in again) == {Status.UNCHANGED: 50}
    assert store.backup() == before
    assert write_report(again) == report

    published = {r.document_id: r.version for r in results if r.version and r.record}
    restricted = [r for r in results if r.record and r.record.doc_type == "ata_restrita"]
    masked = Counter[str]()
    for result in restricted:
        assert result.version
        masked += result.version.masked
    assert sum((v.masked for v in published.values()), Counter[str]()) == masked
    assert masked == {"[CPF]": 4, "[telefone]": 4, "[e-mail]": 2}

    output = capsys.readouterr()
    everything = "\n".join([repr(before), report, output.out, output.err])
    assert all(not find_personal_data(line) for line in report.splitlines())
    for path in BUILDINGS.glob("*/fontes/*.md"):
        source = path.read_text(encoding="utf-8")
        for start, end, _ in find_personal_data(source):
            assert source[start:end] not in everything
    for result in results:
        assert result.document_id and result.document_id not in output.out + output.err

    resident = {
        "profile": "morador",
        "active": True,
        "links": [
            {"building": code.name, "start": "2020-01-01", "end": None} for code in BUILDINGS.iterdir()
        ],
    }
    readable = {record.key for record in library.documents_for(resident, date(2026, 12, 28))}
    assert readable and all(r.record and r.record.key not in readable for r in restricted)


def test_the_command_writes_the_same_report_every_time(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, reports = tmp_path / "predios", tmp_path / "reports"
    add_building(folder, "a", [entry("um")], {"um": make_pdf(lines("Fale com ana@example.com."))})
    assert main([str(folder)], LOCAL, reports) == 0
    first = (reports / "ingestion.md").read_bytes()
    assert "| e-mail | 1 |" in first.decode()
    assert main([str(folder)], LOCAL, reports) == 0
    assert (reports / "ingestion.md").read_bytes() == first
    logged = capsys.readouterr().out.splitlines()[0]
    assert json.loads(logged)["result"] == "ok"


def test_the_command_needs_a_folder_with_documents_and_the_local_environment(tmp_path: Path) -> None:
    empty = tmp_path / "vazia"
    empty.mkdir()
    reports = tmp_path / "reports"
    assert main([], LOCAL, reports) == 2
    assert main([str(tmp_path / "nenhuma")], LOCAL, reports) == 2
    assert main([str(empty)], LOCAL, reports) == 2
    assert main([str(empty)], {"ATRIO_ENVIRONMENT": "prod"}, reports) == 2
    assert not reports.exists()


def test_the_report_folder_is_ignored_by_git() -> None:
    assert REPORTS == ROOT / "reports"
    assert "reports/" in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


def test_what_the_sheet_does_not_confirm_is_blocked(tmp_path: Path) -> None:
    content = [make_pdf(lines(f"Documento número {number}.")) for number in range(9)]
    add_building(
        tmp_path,
        "a",
        [
            entry("certo"),
            entry("sem-tipo", None),
            entry("tipo-estranho", "boleto"),
            entry("sem-arquivo"),
            entry("vazio"),
            entry("sem-data", data="ontem", titulo=None),
            entry("duplo"),
            entry("duplo", "ata_restrita"),
        ],
        {
            "certo": content[0],
            "sem-tipo": content[1],
            "tipo-estranho": content[2],
            "vazio": b"",
            "sem-data": content[3],
            "duplo": content[4],
            "fora-da-ficha": content[5],
        },
    )
    add_building(tmp_path, None, [entry("sem-predio")], {"sem-predio": content[6]})
    add_building(tmp_path, "sem-ficha", None, {"orfao": content[7]})
    results = run(tmp_path)
    assert {name: (result.status, result.reason) for name, result in results.items()} == {
        "certo": (Status.PUBLISHED, None),
        "sem-tipo": (Status.BLOCKED, Reason.NO_TYPE),
        "tipo-estranho": (Status.BLOCKED, Reason.TYPE_WITHOUT_READER),
        "sem-arquivo": (Status.REFUSED, Reason.NO_FILE),
        "vazio": (Status.REFUSED, Refusal.EMPTY),
        "sem-data": (Status.PUBLISHED, None),
        "duplo": (Status.BLOCKED, Reason.REPEATED_ID),
        "fora-da-ficha": (Status.BLOCKED, Reason.NO_TYPE),
        "sem-predio": (Status.BLOCKED, Reason.NO_BUILDING),
        "orfao": (Status.BLOCKED, Reason.NO_BUILDING),
    }
    report = write_report(list(results.values()))
    assert "| a | sem-tipo | sem tipo confirmado | não há |" in report
    assert "| não informado | orfao | sem prédio confirmado | não há |" in report
    assert "| a | sem-arquivo | arquivo não encontrado | não há |" in report
    assert "| a | sem-data | título e data |" in report


@pytest.mark.parametrize("sheet", ["predio: [", "- lista", "", "predio: a\ndocumentos: 3", "\x00"])
def test_an_unreadable_sheet_blocks_only_its_building(tmp_path: Path, sheet: str) -> None:
    add_building(tmp_path, "a", [], {"um": make_pdf(lines("Primeiro."))})
    (tmp_path / "pasta-a" / "ficha.yaml").write_text(sheet, encoding="utf-8")
    add_building(tmp_path, "b", [entry("dois")], {"dois": make_pdf(lines("Segundo."))})
    results = run(tmp_path)
    assert results["um"].reason == Reason.NO_BUILDING
    assert results["dois"].status == Status.PUBLISHED


def test_a_name_with_a_path_does_not_read_outside_the_folder(tmp_path: Path) -> None:
    add_building(tmp_path, "a", [entry("../../fora")], {})
    (tmp_path / "fora.pdf").write_bytes(make_pdf(lines("Fora.")))
    assert run(tmp_path)["../../fora"].reason == Reason.NO_FILE


def test_files_that_are_not_read_appear_in_the_report(tmp_path: Path) -> None:
    folder = tmp_path / "predios"
    add_building(folder, "a", [entry("um")], {"um": make_pdf(lines("Primeiro."))})
    pdfs = folder / "pasta-a" / "pdfs"
    (pdfs / "ata.docx").write_bytes(b"x")
    (folder / "pasta-a" / "solto.pdf").write_bytes(b"x")
    (folder / "ana@example.com.pdf").write_bytes(b"x")
    assert ignored_files(folder) == ["ana@example.com.pdf", "pasta-a/pdfs/ata.docx", "pasta-a/solto.pdf"]
    assert main([str(folder)], LOCAL, tmp_path) == 0
    report = (tmp_path / "ingestion.md").read_text(encoding="utf-8")
    assert "| Arquivos ignorados | 3 |" in report
    assert "| pasta-a/pdfs/ata.docx |" in report
    assert "ana@example.com" not in report


def test_two_files_with_the_same_name_are_blocked(tmp_path: Path) -> None:
    add_building(tmp_path, "a", [entry("um")], {"um": make_pdf(lines("Primeiro."))})
    (tmp_path / "pasta-a" / "pdfs" / "um.PDF").write_bytes(make_pdf(lines("Segundo.")))
    assert run(tmp_path)["um"].reason == Reason.REPEATED_ID


def test_every_marker_of_the_contract_has_a_line_in_the_report() -> None:
    markers = {rule["marker"].strip("[]") for rule in load_contract("privacy/patterns.json")["masked"]}
    report = write_report([])
    assert all(f"| {marker} | 0 |" in report for marker in markers)


def test_the_report_lists_pages_and_tables_to_check(tmp_path: Path) -> None:
    rows = [["Item", "Valor"], ["Limpeza", "10,00"]]
    signatures = lines("Ana Lima          Bia Melo", "Síndica           Secretária", step=14)
    content = make_pdf(table(rows, [120, 90]), image, signatures)
    add_building(tmp_path, "a", [entry("um")], {"um": content})
    result = run(tmp_path)["um"]
    assert result.version
    document = result.version.document
    report = write_report([result])
    assert "| Tabelas sem dúvida | 1 |" in report
    assert f"| a | um | 2 | {LABELS[SkipReason.ONLY_IMAGE]} |" in report
    for refused in document.refused_tables:
        assert f"| a | um | {refused.page} | mantida como texto | {LABELS[refused.reason]} |" in report


def test_the_report_shows_doubtful_and_refused_tables(tmp_path: Path) -> None:
    add_building(tmp_path, "a", [entry("um")], {"um": make_pdf(table([["A", "B"], ["1", "2"]], [90, 90]))})
    result = run(tmp_path)["um"]
    assert result.version
    document = result.version.document
    blocks = tuple(replace(b, doubts=(Doubt.HEADER, Doubt.ROWS)) for b in document.blocks)
    changed = replace(document, blocks=blocks, refused_tables=(RefusedTable(4, NotTable.SUMMARY),))
    report = write_report([replace(result, version=replace(result.version, document=changed))])
    assert "| a | um | 1 | tabela com dúvida | cabeçalho incerto; divisão das linhas incerta |" in report
    assert "| a | um | 4 | mantida como texto | sumário |" in report
    assert "| Tabelas com dúvida | 1 |" in report
    assert "| Tabelas sem dúvida | 0 |" in report


def test_a_table_with_a_split_word_is_published_and_reported(tmp_path: Path) -> None:
    cells = [["Item", "Quem"], ["Poda", "Responsa\nvel"]]
    add_building(tmp_path, "a", [entry("um")], {"um": make_pdf(table(cells, [90, 57]))})
    result = run(tmp_path)["um"]
    assert result.status == Status.PUBLISHED and result.version
    [block] = [b for b in result.version.document.blocks if b.rows]
    assert block.rows == (("Item", "Quem"), ("Poda", "Responsa vel"))
    reason = "palavra, data ou código pode estar partido em duas linhas"
    assert f"| a | um | 1 | tabela com dúvida | {reason} |" in write_report([result])


def test_the_report_masks_names_and_does_not_break_the_table() -> None:
    result = Result("a", "x | 123.456.789-00\n<b>", Status.BLOCKED, Reason.PERSONAL_DATA_IN_ID)
    report = write_report([result])
    assert "123.456" not in report
    assert r"| a | x \| \[CPF\] \<b\> | dado pessoal na identificação | não há |" in report


def test_a_refused_new_version_says_the_previous_one_is_available(tmp_path: Path) -> None:
    library = Library(MemoryStore(), 2000)
    add_building(tmp_path, "a", [entry("um")], {"um": make_pdf(lines("Primeira."))})
    process_folder(tmp_path, library)
    (tmp_path / "pasta-a" / "pdfs" / "um.pdf").write_bytes(b"%PDF-1.4 cortado")
    report = write_report(process_folder(tmp_path, library))
    assert "| a | um | arquivo corrompido | continua disponível |" in report
    sheet = {"predio": {"codigo": "a"}, "documentos": [entry("um", "ata_restrita")]}
    (tmp_path / "pasta-a" / "ficha.yaml").write_text(yaml.safe_dump(sheet), encoding="utf-8")
    report = write_report(process_folder(tmp_path, library))
    assert "continua disponível, só para quem pode ler o tipo antigo e o novo" in report
    director: dict[str, Any] = {"profile": "diretoria", "active": True, "links": []}
    assert library.read(director, date(2026, 12, 28), DocumentKey("a", "um"))


@pytest.mark.parametrize("codes", [Refusal, SkipReason, Doubt, NotTable, Reason])
def test_every_code_has_a_text_in_the_report(codes: type[StrEnum]) -> None:
    assert all(code in LABELS for code in codes)


def test_reads_the_full_name_of_each_building(tmp_path: Path) -> None:
    for code, name in (("a", "nome: Edifício A"), ("b", "nome: ' '"), ("c", "unidades: 3")):
        (tmp_path / code).mkdir()
        (tmp_path / code / "ficha.yaml").write_text(
            f"predio:\n  codigo: {code}\n  {name}\n", encoding="utf-8"
        )
    (tmp_path / "sem-ficha").mkdir()
    assert load_building_names(tmp_path) == {"a": "Edifício A"}
