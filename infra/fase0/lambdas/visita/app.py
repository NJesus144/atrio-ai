"""Emite uma identidade aleatória por visita e guarda perguntas só para ela."""

import hashlib
import secrets
import time
import uuid

from sonda import sondar

TABELA = "atrio-fase0-visitas"
PERFIS = {"gerente", "morador"}
VALIDADE_S = 3600
_tabela = None


def _dynamodb():
    global _tabela
    if _tabela is None:
        import boto3

        _tabela = boto3.resource("dynamodb").Table(TABELA)
    return _tabela


def _chave(token):
    # O banco guarda só o resumo: quem o ler não consegue usar os tokens.
    return "TOKEN#" + hashlib.sha256(token.encode()).hexdigest()


def criar(tabela, perfil, validade_s=VALIDADE_S):
    if perfil not in PERFIS:
        return {"erro": "perfil inválido"}
    token = secrets.token_urlsafe(32)
    tabela.put_item(
        Item={
            "pk": _chave(token),
            "sk": "VISITA",
            "visita": uuid.uuid4().hex,
            "perfil": perfil,
            "expira_em": int(time.time()) + min(int(validade_s), VALIDADE_S),
        }
    )
    return {"token": token}


def _visita(tabela, token):
    item = tabela.get_item(
        Key={"pk": _chave(str(token)), "sk": "VISITA"}, ConsistentRead=True
    ).get("Item")
    # O DynamoDB pode levar dias para apagar o que venceu; por isso conferimos.
    if not item or int(item["expira_em"]) <= time.time():
        return None
    return item


def perguntar(tabela, token, texto):
    visita = _visita(tabela, token)
    if not visita:
        return {"erro": "visita inválida ou vencida"}
    tabela.put_item(
        Item={
            "pk": "VISITA#" + visita["visita"],
            "sk": f"{time.time_ns()}#{uuid.uuid4().hex}",
            "texto": texto,
            "expira_em": visita["expira_em"],
        }
    )
    return {"perfil": visita["perfil"]}


def historico(tabela, token):
    visita = _visita(tabela, token)
    if not visita:
        return {"erro": "visita inválida ou vencida"}
    itens = tabela.query(
        KeyConditionExpression="pk = :pk",
        ExpressionAttributeValues={":pk": "VISITA#" + visita["visita"]},
        ConsistentRead=True,
    )["Items"]
    return {"perfil": visita["perfil"], "perguntas": [i["texto"] for i in itens]}


def handler(evento, _contexto):
    acao = evento["acao"]
    if acao == "sondar":
        return {"sonda": sondar(evento["alvos"])}
    if acao == "criar":
        return criar(_dynamodb(), evento["perfil"], evento.get("validade_s", VALIDADE_S))
    if acao == "perguntar":
        return perguntar(_dynamodb(), evento["token"], evento["texto"])
    if acao == "historico":
        return historico(_dynamodb(), evento["token"])
    return {"erro": "ação desconhecida"}
