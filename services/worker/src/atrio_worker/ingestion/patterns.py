"""Formas de texto reconhecidas pelo leitor e pela divisão."""

import re

ITEM_START = re.compile(r"§|Parágrafo\s|[\u2013•-]\s|[a-z]\)\s")

ARTICLE = re.compile(
    r"(?P<label>(?:Art\.|Artigo)\s*\d+[º°]?(?:-[A-Z])?"
    r"|(?:CLÁUSULA|Cláusula)\s+\d+[ªº]?"
    r"|\d{1,2}(?:\.\d{1,2})+(?=\.(?:\s|$)))"
)
# O número sem mais nada na linha: o assunto vem logo abaixo.
LONE_LABEL = re.compile(rf"{ARTICLE.pattern}[.\s\u2013\u2014-]*")

# Níveis de título que o texto declara, do mais alto para o mais baixo.
NAMED_LEVELS = ("PARTE", "LIVRO", "TÍTULO", "CAPÍTULO", "SEÇÃO", "SUBSEÇÃO")
ORDINAL = "(?:PRIMEIR|SEGUND|TERCEIR|QUART|QUINT|SEXT|SÉTIM|OITAV|NON|DÉCIM|VIGÉSIM|TRIGÉSIM)[OA]"
# O romano só em maiúsculas: "Título civil" não é um nível.
# "C" e "L" sozinhos depois de uma palavra são letras ("Bloco C"), não 100 e 50.
NAMED_HEADING = re.compile(
    rf"\s*((?i:{'|'.join(NAMED_LEVELS)}))\s+(?:(?![CL]\b)[IVXLC]+|\d+|(?i:ÚNIC[OA]|{ORDINAL}(?:\s+{ORDINAL})*))\b"
)

# Como um título começa a numeração: "3.", "2)", "1 -", "b)", "(a)", "II.", "iv)".
ENUMERATOR = re.compile(
    r"\s*\(?(?P<number>\d+(?:\.\d+)*|[IVXLC]+|[ivxl]+|[A-Za-z])(?:(?<=\d)\.?[º°ª])?"
    r"(?:\s*[.)]|\s*[-\u2013\u2014](?=\s)|(?<=[\dº°ª])(?=\s+[A-ZÀ-Ú]|$))"
)
# A numeração depois de uma palavra: "Item 2", "ANEXO II", "Cláusula 1", "CLÁUSULA SEGUNDA".
WORD_NUMBER = re.compile(
    rf"\s*(?P<word>[^\W\d_]{{2,}}|§)\.?(?:\s+|(?<=[§.]))(?P<number>\d+(?:\.\d+)*|(?![CL]\b)[IVXLC]+\b|(?i:{ORDINAL})\b)"
)
