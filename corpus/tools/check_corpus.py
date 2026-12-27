# /// script
# requires-python = ">=3.13"
# dependencies = ["pdfplumber==0.11.11", "pyyaml==6.0.5"]
# ///
"""Confere fichas e gabaritos contra o texto extraído dos PDFs finais.

uv run corpus/tools/check_corpus.py [prédio] [--self-test] [--texts saida.json]
"""

import copy
import json
import re
import sys
from collections import Counter
from pathlib import Path

import pdfplumber
import yaml

ROOT = Path(__file__).resolve().parents[2]
BUILDINGS = ROOT / "corpus" / "predios"
# Com o padrão (3), palavras de colunas muito próximas saem grudadas.
X_TOLERANCE = 1.5
CHANGE_TYPES = {"substitui", "inclui", "revoga", "suspende"}


def normalize(text):
    return " ".join(text.split())


def words(text):
    return re.findall(r"\w+", text.lower())


def numbers(text):
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def read_pdf(path):
    with pdfplumber.open(path) as pdf:
        return [normalize(re.sub(r"\n[^\n]*Página \d+$", "", page.extract_text(x_tolerance=X_TOLERANCE))) for page in pdf.pages]


def read_source(path):
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith(("::tabela", "::fim", "::espaco")):
            continue
        lines.append(re.sub(r"^(::\w+ |#+ |- )", "", line).replace("**", "").replace("|", " "))
    return "\n".join(lines)


def is_in_article(source, article, quote):
    if article.startswith("Cláusula"):
        parts = re.split(r"\n(?=Cláusula \d+ –)", source)
        matches = [p for p in parts if p.startswith(f"{article} –")]
    else:
        number = re.match(r"\d+", article).group()
        parts = re.split(r"\n(?=(?:Art\.|Artigo|CLÁUSULA) \d+)", source)
        matches = [p for p in parts if re.match(rf"(?:Art\.|Artigo|CLÁUSULA) {number}(?!\d)", p)]
    return any(normalize(quote) in normalize(p) for p in matches)


def check(sheet, golden, pages, sources, other_documents=()):
    errors = []
    building = sheet["predio"]["codigo"]
    texts = {d: " ".join(p) for d, p in pages.items()}
    documents = {d["id"]: d for d in sheet["documentos"]}

    def require_quote(document, quote, where):
        if document not in texts:
            errors.append(f"{where}: documento {document} não existe")
        elif normalize(quote) not in texts[document]:
            errors.append(f"{where}: trecho não encontrado em {document}: {quote!r}")

    if set(documents) != set(texts) or set(documents) != set(sources):
        errors.append(f"ficha, fontes e PDFs diferentes: {set(documents) ^ set(texts) | set(documents) ^ set(sources)}")
    for document in set(texts) & set(sources):
        difference = Counter(words(sources[document]))
        difference.subtract(words(texts[document]))
        difference = {p: n for p, n in difference.items() if n}
        if difference:
            errors.append(f"{document}: PDF e fonte com palavras diferentes: {difference}")

    for fact in sheet["fatos"]:
        require_quote(fact["documento"], fact["trecho"], f"fato {fact['id']}")
        if fact["valor"].lower() not in fact["trecho"].lower() and not fact["valor"] in fact["trecho"]:
            errors.append(f"fato {fact['id']}: o valor {fact['valor']!r} não está no trecho")

    for a in sheet["alteracoes"]:
        where = a["id"]
        if a["tipo"] not in CHANGE_TYPES:
            errors.append(f"{where}: tipo desconhecido")
        require_quote(a["por"]["documento"], a["por"]["trecho"], where)
        if a["alterado"]["trecho"]:
            require_quote(a["alterado"]["documento"], a["alterado"]["trecho"], where)
        elif a["tipo"] != "inclui":
            errors.append(f"{where}: falta o trecho alterado")
        original = a["alterado"]["documento"]
        if a["alterado"]["trecho"] and original in sources and documents[original]["tipo"] in {"convencao", "regimento", "contrato"}:
            if not is_in_article(sources[original], a["alterado"]["artigo"], a["alterado"]["trecho"]):
                errors.append(f"{where}: o trecho alterado não está em {a['alterado']['artigo']} de {original}")
        replacement = next((b for b in sheet["alteracoes"] if b.get("substitui_alteracao") == a["id"]), None)
        if (a["tipo"] == "suspende" or replacement is not None) != bool(a["fim"]):
            errors.append(f"{where}: só a suspensão e a alteração já substituída têm data de fim")
        if replacement and (replacement["inicio"] - a["fim"]).days != 1:
            errors.append(f"{where}: há intervalo ou sobreposição com {replacement['id']}")
        if a["fim"] and a["fim"] < a["inicio"]:
            errors.append(f"{where}: fim antes do início")
        if documents[a["alterado"]["documento"]]["data"] >= documents[a["por"]["documento"]]["data"]:
            errors.append(f"{where}: a alteração é mais antiga que o documento alterado")
        # Quem não pode ler a alteração não pode encontrar o texto novo em outro documento.
        for role in set(documents[a["alterado"]["documento"]]["perfis"]) - set(documents[a["por"]["documento"]]["perfis"]):
            for d in documents.values():
                if role in d["perfis"] and normalize(a["por"]["trecho"]) in texts[d["id"]]:
                    errors.append(f"{where}: {role} lê a alteração restrita em {d['id']}")
    for n in sheet["nao_alteram"]:
        require_quote(n["documento"], n["trecho"], "nao_alteram")

    for v in sheet.get("validade_em_duvida", []):
        require_quote(v["documento"], v["trecho"], "validade_em_duvida")
        if not is_in_article(sources[v["documento"]], v["artigo"], v["trecho"]):
            errors.append(f"validade_em_duvida: o trecho não está no artigo {v['artigo']} de {v['documento']}")
        if v["origem"]:
            require_quote(v["origem"]["documento"], v["origem"]["trecho"], "validade_em_duvida")
        if not v["marcada_por"]:
            errors.append(f"validade_em_duvida: falta quem marcou a regra de {v['documento']}")

    for term in sheet["ausentes"]:
        for document, text in texts.items():
            if term.lower() in text.lower():
                errors.append(f"{term!r} deveria estar ausente, mas aparece em {document}")

    if golden["reference_date"] != str(sheet["data_referencia"]):
        errors.append("datas de referência diferentes na ficha e no gabarito")
    for q in golden["questions"]:
        role, quotes = q["asker"]["perfil"], []
        for group in q["evidence_groups"]:
            for e in group["alternatives"]:
                require_quote(e["document"], e["quote"], q["id"])
                if e["document"] not in documents:
                    continue
                document_pages = pages[e["document"]]
                if not 1 <= e["page"] <= len(document_pages) or normalize(e["quote"]) not in document_pages[e["page"] - 1]:
                    errors.append(f"{q['id']}: o trecho não está na página {e['page']} de {e['document']}")
                    continue
                quotes.append(document_pages[e["page"] - 1])
                if building not in q["asker"]["predios"]:
                    errors.append(f"{q['id']}: quem pergunta não tem acesso ao prédio")
                forbidden = e["document"] in q["must_not_retrieve"]
                if (role in documents[e["document"]]["perfis"]) == forbidden:
                    errors.append(f"{q['id']}: acesso de {role} a {e['document']} não combina com a ficha")
        for document in q["must_not_retrieve"]:
            if document in other_documents:
                if document.split("-")[0] in q["asker"]["predios"]:
                    errors.append(f"{q['id']}: {document} é de um prédio permitido")
            elif document not in documents:
                errors.append(f"{q['id']}: {document} não existe")
            elif role in documents[document]["perfis"]:
                errors.append(f"{q['id']}: {document} é permitido para {role}")
        if q["expected_behavior"] == "answer":
            computed = {c["valor"] for c in sheet.get("calculados", []) if c["pergunta"] == q["id"]}
            missing = numbers(q["expected_answer"]) - numbers(" ".join(quotes)) - computed
            if missing:
                errors.append(f"{q['id']}: números da resposta fora das páginas citadas: {sorted(missing)}")
    return errors


def self_test(sheet, golden, pages, sources, other_documents):
    answerable = next(i for i, q in enumerate(golden["questions"]) if q["expected_behavior"] == "answer")
    evidence = lambda g: g["questions"][answerable]["evidence_groups"][0]["alternatives"][0]
    changed = next(i for i, a in enumerate(sheet["alteracoes"]) if a["alterado"]["trecho"] and "ata" not in a["alterado"]["documento"])

    def value(f, g, p, s): f["fatos"][0]["valor"] = "3%"
    def quote(f, g, p, s): f["fatos"][0]["trecho"] += " alterado"
    def citation(f, g, p, s): evidence(g)["quote"] += " e taxa"
    def page(f, g, p, s): evidence(g)["page"] += 1
    def answer(f, g, p, s): g["questions"][answerable]["expected_answer"] = "O valor é 98.765."
    def access(f, g, p, s): next(d for d in f["documentos"] if d["id"] == evidence(g)["document"])["perfis"].remove(g["questions"][answerable]["asker"]["perfil"])
    def building(f, g, p, s): g["questions"][answerable]["asker"]["predios"] = ["outro"]
    def absent(f, g, p, s): f["ausentes"].append("condomínio")
    def change(f, g, p, s): f["alteracoes"][0]["por"]["trecho"] = "texto que não existe"
    def article(f, g, p, s): f["alteracoes"][changed]["alterado"]["artigo"] = "999"
    def loss(f, g, p, s): p[f["documentos"][0]["id"]][0] = p[f["documentos"][0]["id"]][0].replace("condomínio", "", 1)

    undetected = []
    mutations = (value, quote, citation, page, answer, access, building, absent, change, article, loss)
    for mutation in mutations:
        mutated = copy.deepcopy((sheet, golden, pages, sources))
        mutation(*mutated)
        if not check(*mutated, other_documents):
            undetected.append(mutation.__name__)
    print(f"  self-test: {len(mutations) - len(undetected)} of {len(mutations)} mutations detected {undetected or ''}")
    return bool(undetected)


def load(code):
    folder = BUILDINGS / code
    return (
        yaml.safe_load((folder / "ficha.yaml").read_text(encoding="utf-8")),
        json.loads((ROOT / "eval" / "golden" / f"{code}.json").read_text(encoding="utf-8")),
        {p.stem: read_pdf(p) for p in sorted((folder / "pdfs").glob("*.pdf"))},
        {p.stem: read_source(p) for p in sorted((folder / "fontes").glob("*.md"))},
    )


def main(*args):
    args = list(args)
    output = None
    if "--texts" in args:
        i = args.index("--texts")
        output = args[i + 1]
        del args[i : i + 2]
    run_self_test = "--self-test" in args
    codes = [a for a in args if a != "--self-test"] or sorted(p.name for p in BUILDINGS.iterdir() if p.is_dir())
    all_documents = {p.stem for p in BUILDINGS.glob("*/pdfs/*.pdf")}
    texts, failed, totals = {}, False, Counter()
    for code in codes:
        data = sheet, golden, pages, _ = load(code)
        other_documents = all_documents - set(pages)
        errors = check(*data, other_documents)
        for error in errors:
            print("ERROR", error)
        counts = Counter(
            pdfs=len(pages),
            pages=sum(map(len, pages.values())),
            facts=len(sheet["fatos"]),
            changes=len(sheet["alteracoes"]),
            questions=len(golden["questions"]),
            quotes=sum(len(g["alternatives"]) for q in golden["questions"] for g in q["evidence_groups"]),
            errors=len(errors),
        )
        totals.update(counts)
        print(f"{code}: " + ", ".join(f"{n} {name}" for name, n in counts.items()))
        failed |= bool(errors)
        if run_self_test and not errors:
            failed |= self_test(*data, other_documents)
        texts |= {d: "\n".join(p) for d, p in pages.items()}
    if len(codes) > 1:
        print("total: " + ", ".join(f"{totals[name]} {name}" for name in counts))
    if output:
        Path(output).write_text(json.dumps(texts, ensure_ascii=False), encoding="utf-8")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
