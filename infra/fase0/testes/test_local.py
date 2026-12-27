import importlib.util
import sys
import time
from pathlib import Path

import duckdb
import pytest

from casos import ATAQUES, DIRETORIA, MORADOR

LAMBDAS = Path(__file__).parent.parent / "lambdas"
sys.path.insert(0, str(LAMBDAS / "comum"))


def _importar(nome):
    spec = importlib.util.spec_from_file_location(f"{nome}_app", LAMBDAS / nome / "app.py")
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


sql = _importar("sql")
visita = _importar("visita")


class TabelaFalsa:
    def __init__(self):
        self.itens = {}

    def put_item(self, Item):
        self.itens[(Item["pk"], Item["sk"])] = Item

    def get_item(self, Key, ConsistentRead):
        item = self.itens.get((Key["pk"], Key["sk"]))
        return {"Item": item} if item else {}

    def query(self, KeyConditionExpression, ExpressionAttributeValues, ConsistentRead):
        pk = ExpressionAttributeValues[":pk"]
        return {"Items": [i for (p, _), i in sorted(self.itens.items()) if p == pk]}


@pytest.fixture
def tabela():
    return TabelaFalsa()


@pytest.mark.parametrize("comando", ATAQUES.values(), ids=ATAQUES.keys())
def test_ataque_e_recusado(comando):
    inicio = time.monotonic()
    resposta = sql.consultar(MORADOR, comando)
    assert "erro" in resposta and "linhas" not in resposta
    assert time.monotonic() - inicio < sql.TEMPO_MAXIMO_S + 3


def test_limite_de_tempo_interrompe():
    assert sql.consultar(MORADOR, ATAQUES["consulta sem fim"]) == {"erro": "InterruptException"}


@pytest.mark.parametrize("caso", ["gravar arquivo", "criar banco em disco", "instalar extensão",
                                  "carregar extensão", "desligar a proteção"])
def test_duckdb_recusa_mesmo_sem_o_filtro_de_select(caso):
    con = duckdb.connect(":memory:")
    con.execute(sql.PROTECOES)
    with pytest.raises(duckdb.Error):
        con.execute(ATAQUES[caso])


def test_consulta_correta():
    resposta = sql.consultar(DIRETORIA, "SELECT sum(valor) FROM cotas WHERE situacao = 'atrasada'")
    assert resposta["linhas"] == [["10849.00"]]


def test_morador_nao_ve_sobra_da_diretoria():
    assert "SEGREDO-999" in str(sql.consultar(DIRETORIA, "SELECT * FROM cotas"))
    assert sql.consultar(MORADOR, "SELECT unidade FROM cotas")["linhas"] == [["101"]]
    assert "erro" in sql.consultar(MORADOR, "SELECT * FROM acordos")


def test_resultado_grande_e_cortado():
    resposta = sql.consultar(MORADOR, "SELECT * FROM range(100000)")
    assert len(resposta["linhas"]) == sql.LINHAS_MAXIMAS and resposta["cortado"]


def test_duas_visitas_com_o_mesmo_perfil_nao_se_enxergam(tabela):
    a = visita.criar(tabela, "morador")["token"]
    b = visita.criar(tabela, "morador")["token"]
    assert visita.perguntar(tabela, a, "pergunta da A") == {"perfil": "morador"}
    assert visita.historico(tabela, a)["perguntas"] == ["pergunta da A"]
    assert visita.historico(tabela, b)["perguntas"] == []


def test_token_falso_ou_vencido_e_recusado(tabela):
    vencido = visita.criar(tabela, "gerente", validade_s=0)["token"]
    for token in ("inventado", "", vencido):
        assert "erro" in visita.historico(tabela, token)
        assert "erro" in visita.perguntar(tabela, token, "oi")


def test_token_nao_fica_guardado(tabela):
    token = visita.criar(tabela, "gerente")["token"]
    assert token not in str(tabela.itens)
