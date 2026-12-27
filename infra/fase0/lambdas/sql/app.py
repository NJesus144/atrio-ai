"""Executa SQL não confiável sobre as linhas recebidas, e nada além delas."""

import os
import threading
import uuid

import duckdb

from sonda import sondar

INSTANCIA = uuid.uuid4().hex
TEMPO_MAXIMO_S = 3
LINHAS_MAXIMAS = 200
TIPOS = {"VARCHAR", "INTEGER", "DATE", "DECIMAL(12,2)"}

# A trava vem por último: depois dela, nenhuma configuração muda.
PROTECOES = """
SET memory_limit = '256MB';
SET threads = 1;
SET temp_directory = '';
SET python_enable_replacements = false;
SET allow_community_extensions = false;
SET autoinstall_known_extensions = false;
SET autoload_known_extensions = false;
SET enable_external_access = false;
SET lock_configuration = true;
"""


def _nome(texto):
    if not texto.isidentifier():
        raise ValueError("nome inválido")
    return f'"{texto}"'


def _carregar(con, tabelas):
    for tabela, dados in tabelas.items():
        colunas = dados["colunas"]
        if not set(colunas.values()) <= TIPOS:
            raise ValueError("tipo inválido")
        campos = ", ".join(f"{_nome(c)} {t}" for c, t in colunas.items())
        con.execute(f"CREATE TABLE {_nome(tabela)} ({campos})")
        if dados["linhas"]:
            marcas = ", ".join("?" for _ in colunas)
            con.executemany(
                f"INSERT INTO {_nome(tabela)} VALUES ({marcas})", dados["linhas"]
            )


def consultar(tabelas, sql):
    # Um banco novo por consulta: a AWS reaproveita a Lambda entre pessoas.
    con = duckdb.connect(":memory:")
    relogio = threading.Timer(TEMPO_MAXIMO_S, con.interrupt)
    try:
        _carregar(con, tabelas)
        con.execute(PROTECOES)
        comandos = duckdb.extract_statements(sql)
        if len(comandos) != 1 or comandos[0].type != duckdb.StatementType.SELECT:
            return {"erro": "somente um SELECT é permitido"}
        relogio.start()
        cursor = con.execute(comandos[0])
        linhas = cursor.fetchmany(LINHAS_MAXIMAS + 1)
        return {
            "colunas": [c[0] for c in cursor.description],
            "linhas": [[None if v is None else str(v) for v in l] for l in linhas[:LINHAS_MAXIMAS]],
            "cortado": len(linhas) > LINHAS_MAXIMAS,
        }
    except duckdb.Error as erro:
        return {"erro": type(erro).__name__}
    finally:
        relogio.cancel()
        con.close()


def handler(evento, _contexto):
    if evento["acao"] == "sondar":
        return {"instancia": INSTANCIA, "sonda": sondar(evento["alvos"])}
    resposta = consultar(evento["tabelas"], evento["sql"])
    return {"instancia": INSTANCIA, "tmp": sorted(os.listdir("/tmp")), **resposta}
