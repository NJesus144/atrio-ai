# Átrio AI

Assistente que responde perguntas usando documentos e planilhas de uma administradora de condomínios, com citação da fonte e acesso por pessoa.

**Situação:** em construção. Existem a base da infraestrutura, os documentos, as perguntas com gabarito e a base do código. O sistema ainda não responde perguntas.

## Código

| Pasta | O que contém |
|---|---|
| `services/api` | API em TypeScript |
| `services/worker` | Ingestão e perguntas, em Python |
| `contracts` | Regras e formatos usados pelos dois |
| `corpus` e `eval` | Documentos fictícios e perguntas com gabarito |

Para conferir cada parte, sem acessar a AWS nem serviço pago:

```bash
scripts/checks/check_services.sh worker
scripts/checks/check_services.sh api
```

Para processar os documentos no computador, sem nuvem, e gravar o relatório em `reports/ingestion.md` (pasta fora do git):

```bash
cd services/worker
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.local ../../corpus/predios
```

Para passar as perguntas do gabarito pelo caminho inteiro, com o modelo simulado, e gravar o relatório em `reports/evaluation.md`:

```bash
cd services/worker
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.evaluation.run ../../corpus/predios ../../eval/golden
```

Para comparar as buscas por palavras, por significado e as duas juntas, prepare antes os vetores dos trechos e das perguntas. O primeiro comando só mostra quantos faltam e o custo máximo; com `--paid`, chama o Cohere no Bedrock com o acesso de `aws login`. O segundo usa só os vetores guardados, sem rede e sem custo, e grava o relatório em `reports/search-comparison.md`:

```bash
cd services/worker
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.evaluation.vectors ../../corpus/predios ../../eval/golden
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.evaluation.compare ../../corpus/predios ../../eval/golden
```

Para responder às perguntas com o Claude Haiku e a busca escolhida na comparação, informe os códigos das perguntas ou nenhum, para todas. Sem `--paid`, o comando só mostra quantas faltam e o custo máximo. As respostas ficam na pasta de dados, em `answers/`, e uma execução interrompida continua sem cobrar de novo:

```bash
cd services/worker
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.evaluation.answers ../../corpus/predios ../../eval/golden aurora-01 porto-03
```

Para avaliar as respostas guardadas com a avaliadora (`gpt-6.2-sol`) e gravar o relatório em `reports/answers.md`. Sem `--paid`, o comando só mostra quantas notas faltam e o custo máximo; os códigos das perguntas, se informados, limitam o que é chamado:

```bash
cd services/worker
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.evaluation.judging ../../corpus/predios ../../eval/golden
```

Para a revisão de uma pessoa, o primeiro comando grava em `reports/review.md` uma folha com 30 respostas, sem as notas. Depois de marcar a folha, o segundo mostra onde a pessoa e a avaliadora concordam e divergem. Nenhum dos dois chama serviço:

```bash
cd services/worker
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.evaluation.review sheet ../../eval/golden
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.evaluation.review check ../../eval/golden
```

Para ver quanto já foi gasto com serviços pagos e quanto falta para cada teto, sem chave e sem rede:

```bash
cd services/worker
ATRIO_ENVIRONMENT=local PYTHONPATH=src uv run python -m atrio_worker.spending
```

Os gastos, as respostas e os vetores guardados ficam em `~/.local/share/atrio-ai` (troque com `ATRIO_DATA_FOLDER`). As chaves ficam em `~/.config/atrio-ai/keys.env` (troque com `ATRIO_KEYS_FILE`), com uma linha `ANTHROPIC_API_KEY=` e outra `OPENAI_API_KEY=`, e só o dono pode ler o arquivo (`chmod 600`).

## Infraestrutura

| Pasta | O que contém | Quem aplica |
|---|---|---|
| `infra/base` | Login do GitHub na AWS, permissões, estado do Terraform e alerta de gasto | Uma pessoa, pelo terminal |
| `infra/fase0` | Testes temporários da arquitetura, apagados no final | Pipeline, após aprovação |

A pipeline usa acesso temporário, sem chave da AWS guardada no GitHub. Ela calcula o plano na `main`, espera a aprovação no ambiente `aws` e aplica exatamente o plano aprovado. Pull requests não acessam a AWS.
