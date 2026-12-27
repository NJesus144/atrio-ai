# /// script
# requires-python = ">=3.13"
# dependencies = ["reportlab==5.2.0", "pyyaml==6.0.5"]
# ///
"""Transforma os textos de um prédio em PDFs.

uv run corpus/tools/generate_pdfs.py aurora

Marcação aceita nos textos: "# título", "## seção", "- item", **negrito**,
"::centro", "::aviso", "::espaco" e tabelas entre "::tabela TIPO larguras" e "::fim".
Tipos de tabela: bordas, livre (sem bordas, texto quebrado) e proxima (sem bordas, colunas coladas).
"""

import re
import sys
from pathlib import Path
from xml.sax.saxutils import escape

import yaml
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

BUILDINGS = Path(__file__).resolve().parents[1] / "predios"
SERIF_TYPES = {"convencao", "contrato", "aditivo"}


def build_styles(kind):
    serif = kind in SERIF_TYPES
    font, bold = ("Times-Roman", "Times-Bold") if serif else ("Helvetica", "Helvetica-Bold")
    size = 11.5 if serif else 10.5
    base = ParagraphStyle("texto", fontName=font, fontSize=size, leading=size * 1.45, spaceAfter=7)
    make_style = lambda name, **options: ParagraphStyle(name, parent=base, **options)
    return {
        "texto": make_style("corrido", alignment=TA_JUSTIFY),
        "linhas": base,
        "titulo": make_style("titulo", fontName=bold, fontSize=15, leading=20, alignment=TA_CENTER),
        "secao": make_style("secao", fontName=bold, fontSize=size + 0.5, spaceBefore=9, spaceAfter=5, keepWithNext=1),
        "centro": make_style("centro", alignment=TA_CENTER),
        "aviso": make_style("aviso", fontName=bold, alignment=TA_CENTER, borderColor=colors.black, borderWidth=0.8, borderPadding=5, spaceBefore=8, spaceAfter=14),
        "item": make_style("item", leftIndent=14, bulletIndent=3),
        "celula": make_style("celula", fontSize=9.5, leading=12, spaceAfter=0),
        "cabecalho": make_style("cabecalho", fontName=bold, fontSize=9.5, leading=12, spaceAfter=0),
    }


def format_text(text):
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escape(text))


def build_table(kind, widths, lines, styles):
    cells = [
        [Paragraph(format_text(c.strip()), styles["cabecalho" if i == 0 else "celula"]) for c in line.split("|")]
        for i, line in enumerate(lines)
    ]
    rules = [("VALIGN", (0, 0), (-1, -1), "TOP")]
    if kind == "bordas":
        rules += [("GRID", (0, 0), (-1, -1), 0.6, colors.black), ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke)]
    elif kind == "proxima":
        rules += [("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 1)]
    elif kind != "livre":
        raise ValueError(f"tipo de tabela desconhecido: {kind}")
    return Table(cells, colWidths=widths, style=TableStyle(rules), hAlign="LEFT", repeatRows=1, spaceBefore=4, spaceAfter=10)


def build_story(text, styles):
    parts, closing = [], None
    lines = iter(text.splitlines())
    paragraph = []

    def flush():
        if paragraph:
            name = "linhas" if len(paragraph) > 1 else "texto"
            target = parts if closing is None else closing
            target.append(Paragraph("<br/>".join(map(format_text, paragraph)), styles[name]))
            paragraph.clear()

    for line in lines:
        if line.startswith(("#", "::", "- ")) or not line.strip():
            flush()
        if not line.strip():
            continue
        if line.startswith("## "):
            parts.append(Paragraph(format_text(line[3:]), styles["secao"]))
        elif line.startswith("# "):
            parts.append(Paragraph(format_text(line[2:]), styles["titulo"]))
        elif line.startswith("- "):
            parts.append(Paragraph(format_text(line[2:]), styles["item"], bulletText="–"))
        elif line.startswith("::espaco"):
            closing = [Spacer(1, 22)]
        elif line.startswith("::tabela "):
            _, kind, widths = line.split()
            rows = []
            for row in lines:
                if row == "::fim":
                    break
                rows.append(row)
            parts.append(build_table(kind, [float(v) for v in widths.split(",")], rows, styles))
        elif line.startswith("::"):
            name, content = line[2:].split(" ", 1)
            parts.append(Paragraph(format_text(content), styles[name]))
        else:
            paragraph.append(line)
    flush()
    if closing:
        parts.append(KeepTogether(closing))
    return parts


def generate(code):
    folder = BUILDINGS / code
    sheet = yaml.safe_load((folder / "ficha.yaml").read_text(encoding="utf-8"))
    building = sheet["predio"]["nome"]
    (folder / "pdfs").mkdir(exist_ok=True)
    for document in sheet["documentos"]:
        text = (folder / "fontes" / f"{document['id']}.md").read_text(encoding="utf-8")

        def footer(canvas, pdf):
            canvas.setFont("Helvetica", 8)
            canvas.drawString(2.5 * cm, 1.3 * cm, building)
            canvas.drawRightString(A4[0] - 2.5 * cm, 1.3 * cm, f"Página {pdf.page}")

        SimpleDocTemplate(
            str(folder / "pdfs" / f"{document['id']}.pdf"),
            pagesize=A4,
            leftMargin=2.5 * cm,
            rightMargin=2.5 * cm,
            topMargin=2.2 * cm,
            bottomMargin=2.2 * cm,
            title=document["titulo"],
            author="Vértice Administração Condominial",
            invariant=1,  # o mesmo texto gera sempre o mesmo arquivo
        ).build(build_story(text, build_styles(document["tipo"])), onFirstPage=footer, onLaterPages=footer)
        print(f"generated {document['id']}.pdf")


if __name__ == "__main__":
    generate(sys.argv[1])
