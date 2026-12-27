# Átrio AI

Assistente que responde perguntas usando documentos e planilhas de uma administradora de condomínios, com citação da fonte e acesso por pessoa.

**Situação:** em construção. Nesta etapa existe só a base da infraestrutura.

## Infraestrutura

| Pasta | O que contém | Quem aplica |
|---|---|---|
| `infra/base` | Login do GitHub na AWS, permissões, estado do Terraform e alerta de gasto | Uma pessoa, pelo terminal |
| `infra/fase0` | Testes temporários da arquitetura, apagados no final | Pipeline, após aprovação |

A pipeline usa acesso temporário, sem chave da AWS guardada no GitHub. Ela calcula o plano na `main`, espera a aprovação no ambiente `aws` e aplica exatamente o plano aprovado. Pull requests não acessam a AWS.
