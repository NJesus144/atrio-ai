"""Transforma o plano do Terraform em uma lista curta para quem aprova."""

import json
import sys
from pathlib import Path

ACOES = {("create",): "criar", ("delete",): "apagar", ("update",): "alterar",
         ("delete", "create"): "recriar", ("create", "delete"): "recriar"}

propositos = json.loads((Path(__file__).parent / "propositos.json").read_text())
plano = json.load(sys.stdin)
linhas = []
for item in plano.get("resource_changes", []):
    acao = ACOES.get(tuple(item["change"]["actions"]))
    if acao:
        estado = item["change"]["after"] or item["change"]["before"]
        nome = estado.get("function_name") or estado.get("name") or (estado.get("tags") or {}).get("Name", "")
        proposito = propositos.get(item["address"], "⚠️ sem descrição")
        linhas.append(f"| {acao} | {item['type'].removeprefix('aws_')} | `{nome}` | {proposito} |")

print("# O que você está aprovando\n")
print("Recursos temporários da fase 0. Nada aqui faz parte da arquitetura final.\n")
if linhas:
    print(f"**{len(linhas)} mudanças.**\n\n| Ação | Serviço | Nome | Para que serve |\n|---|---|---|---|")
    print("\n".join(sorted(linhas)))
else:
    print("Nenhuma mudança. Aprovar apenas repete os testes.")
