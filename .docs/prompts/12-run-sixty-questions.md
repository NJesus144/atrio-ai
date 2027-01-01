# 12. Teste completo com as 60 perguntas

## Objetivo

Um comando local que passa as 60 perguntas de `eval/golden` pelo caminho inteiro e grava um relatório em português, fora do git.

## Escopo

- Usa o acervo de `corpus/predios` e as tarefas 09, 10 e 11, com o modelo simulado. Sem rede e sem custo.
- A pessoa e a data de cada pergunta saem do gabarito.

## Regras

**Medidas da busca**, só nas perguntas com evidência
- Parte das evidências nos 5 trechos da busca: média geral, por prédio e por tipo de pergunta, sempre com a quantidade.
- Em quantas perguntas apareceu ao menos uma evidência e em quantas apareceram todas.
- As mesmas contas no material final, depois das regras atuais.
- Lista das perguntas em que faltou evidência, para comparar depois com a busca por significado.
- Estes números são informação: não fazem o comando falhar. O relatório mostra ao lado o mínimo de 80%.

**Falhas graves**: o comando lista e termina com erro se houver
- documento que a pessoa não pode ler no resultado da busca, no material ou na resposta;
- texto antigo de uma mudança em vigor no material;
- regra em dúvida no material sem a marca;
- citação que não existe no documento;
- item de `must_not_retrieve` no material.

A conferência usa `contracts/access`, as fichas e o gabarito diretamente, e não o resultado das etapas que confere. Um teste desliga cada proteção e mostra que o comando percebe.

**Relatório**
- Diz claramente que o modelo é simulado e que a qualidade das respostas não foi medida.
- Inclui os limites conhecidos da entrega 2.

**Tempo**
- O comando termina em cerca de um minuto.

## Fora do escopo

Mudar o gabarito ou a busca para melhorar o número, avaliação por IA e chamadas pagas.
