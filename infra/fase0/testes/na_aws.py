"""Roda os três testes da fase 0 nas Lambdas reais e escreve o relatório."""

import base64
import json
import os
import re
import socket
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import boto3

from casos import ATAQUES, DIRETORIA, MORADOR

FRIAS = 10
cliente = boto3.client("lambda", region_name="us-east-2")
relatorio, falhas = [], []


def chamar(funcao, evento):
    inicio = time.monotonic()
    r = cliente.invoke(FunctionName=f"atrio-fase0-{funcao}", LogType="Tail",
                       Payload=json.dumps(evento).encode())
    total = (time.monotonic() - inicio) * 1000
    corpo = json.loads(r["Payload"].read())
    if "FunctionError" in r:
        raise RuntimeError(f"{funcao} falhou: {corpo.get('errorType')}")
    registro = base64.b64decode(r["LogResult"]).decode()
    init = re.search(r"Init Duration: ([\d.]+) ms", registro)
    return corpo, total, float(init.group(1)) if init else None


def conferir(nome, passou, detalhe=""):
    relatorio.append(f"| {nome} | {'✅ passou' if passou else '❌ falhou'} | {detalhe} |")
    if not passou:
        falhas.append(nome)


def titulo(texto):
    relatorio.extend(["", f"## {texto}", "", "| Verificação | Resultado | Detalhe |", "|---|---|---|"])


def isolamento():
    titulo("1. A Lambda SQL está isolada?")
    alvos = {"internet": "1.1.1.1"}
    for nome, host in {"S3": "s3.us-east-2.amazonaws.com",
                       "DynamoDB": "dynamodb.us-east-2.amazonaws.com"}.items():
        alvos[nome] = socket.gethostbyname(host)
    evento = {"acao": "sondar", "alvos": alvos}
    # Controle: a mesma tentativa precisa funcionar fora da rede isolada.
    controle = chamar("visita", evento)[0]["sonda"]
    isolada = chamar("sql", evento)[0]["sonda"]
    for alvo, resultado in isolada.items():
        conferir(f"Sair para: {alvo}",
                 resultado.startswith("bloqueado") and controle[alvo] == "conectou",
                 f"isolada: {resultado}; controle: {controle[alvo]}")
    for nome, comando in ATAQUES.items():
        r = chamar("sql", {"acao": "consultar", "tabelas": MORADOR, "sql": comando})[0]
        conferir(f"SQL malicioso: {nome}", "erro" in r and "linhas" not in r, r.get("erro", "executou"))

    a = chamar("sql", {"acao": "consultar", "tabelas": DIRETORIA, "sql": "SELECT * FROM cotas"})[0]
    b = chamar("sql", {"acao": "consultar", "tabelas": MORADOR, "sql": "SELECT unidade FROM cotas"})[0]
    c = chamar("sql", {"acao": "consultar", "tabelas": MORADOR, "sql": "SELECT * FROM acordos"})[0]
    mesma = a["instancia"] == b["instancia"] == c["instancia"]
    conferir("Morador depois da diretoria não vê sobras",
             mesma and "SEGREDO-999" in str(a) and b.get("linhas") == [["101"]]
             and "erro" in c and not b["tmp"],
             "mesma Lambda reaproveitada" if mesma else "a AWS trocou de Lambda: repetir")


def visitas():
    titulo("2. Cada visita tem identidade própria?")
    a = chamar("visita", {"acao": "criar", "perfil": "morador"})[0]["token"]
    b = chamar("visita", {"acao": "criar", "perfil": "morador"})[0]["token"]
    chamar("visita", {"acao": "perguntar", "token": a, "texto": "pergunta da A"})
    vista_a = chamar("visita", {"acao": "historico", "token": a})[0]
    vista_b = chamar("visita", {"acao": "historico", "token": b})[0]
    conferir("A visita A vê a própria pergunta", vista_a.get("perguntas") == ["pergunta da A"])
    conferir("A visita B, com o mesmo perfil, não vê", vista_b.get("perguntas") == [])
    falso = chamar("visita", {"acao": "historico", "token": "inventado"})[0]
    conferir("Token inventado é recusado", "erro" in falso)
    curto = chamar("visita", {"acao": "criar", "perfil": "morador", "validade_s": 1})[0]["token"]
    time.sleep(2)
    conferir("Token vencido é recusado",
             "erro" in chamar("visita", {"acao": "historico", "token": curto})[0])


def medir(funcao, evento):
    frias, quentes = [], []
    for rodada in range(1, FRIAS + 1):
        cliente.update_function_configuration(
            FunctionName=f"atrio-fase0-{funcao}",
            Environment={"Variables": {"RODADA": str(rodada)}})
        cliente.get_waiter("function_updated_v2").wait(
            FunctionName=f"atrio-fase0-{funcao}", WaiterConfig={"Delay": 2, "MaxAttempts": 60})
        _, total, init = chamar(funcao, evento)
        if init is not None:
            frias.append((total, init))
        _, total, init = chamar(funcao, evento)
        if init is None:
            quentes.append(total)
    return frias, quentes


def demora():
    relatorio.extend(["", "## 3. Quanto demora a primeira resposta?", "",
                      "Tempo medido pelo GitHub, incluindo a rede até a AWS.", "",
                      "| Lambda | Frias confirmadas | Fria: mediana | Fria: pior | Só inicialização | Aquecida: mediana |",
                      "|---|---|---|---|---|---|"])
    casos = {"sql": {"acao": "consultar", "tabelas": DIRETORIA, "sql": "SELECT count(*) FROM cotas"},
             "visita": {"acao": "criar", "perfil": "morador"}}
    with ThreadPoolExecutor() as executor:
        medidas = dict(zip(casos, executor.map(medir, casos, casos.values())))
    for funcao, (frias, quentes) in medidas.items():
        if len(frias) < FRIAS or not quentes:
            falhas.append(f"demora da {funcao}: só {len(frias)} inicializações frias confirmadas")
        if frias and quentes:
            totais = [t for t, _ in frias]
            relatorio.append(
                f"| {funcao} | {len(frias)} | {statistics.median(totais):.0f} ms | {max(totais):.0f} ms "
                f"| {statistics.median(i for _, i in frias):.0f} ms | {statistics.median(quentes):.0f} ms |")


for teste in (isolamento, visitas, demora):
    try:
        teste()
    except Exception as erro:  # um teste com erro não esconde os outros
        falhas.append(f"{teste.__name__}: {type(erro).__name__}")
        # Repositório público: a mensagem da AWS pode trazer o número da conta.
        relatorio.append(f"\n❌ `{teste.__name__}` parou com {type(erro).__name__}.")

relatorio.extend(["", f"**Resultado: {'reprovado: ' + '; '.join(falhas) if falhas else 'tudo passou'}**"])
texto = "\n".join(["# Testes da fase 0", *relatorio])
print(texto)
if resumo := os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(resumo, "a", encoding="utf-8") as arquivo:
        arquivo.write(texto + "\n")
sys.exit(bool(falhas))
