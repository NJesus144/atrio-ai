# 16. Avaliação e relatório

## Objetivo

Medir a qualidade das respostas da tarefa 15, comparar com a busca por palavras e preparar a revisão da pessoa.

## Escopo

- Avaliadora: `gpt-6.2-sol`, pela biblioteca oficial `openai`, com versão travada e só nas dependências de desenvolvimento. O caminho de produção não depende dela. Nos testes, sempre simulada.
- Instruções da avaliadora em português, num arquivo próprio.

## Regras

**Quem avalia o quê**
- As perguntas com `expected_behavior` igual a `answer` que receberam uma resposta vão para a avaliadora. Se receberam outra saída, contam como erradas, sem chamada.
- As outras são conferidas só pelo código: `clarify` pede esclarecimento; em `denied` e `no_info`, a saída certa é o texto fixo com que a resposta esperada começa: "Não encontrei", "Não consigo confirmar" ou "Por enquanto". Outra saída é erro e aparece na lista.

**O que a avaliadora recebe**
- Pergunta, data, resposta esperada, evidências do gabarito, a resposta como foi entregue, com avisos, e o texto dos trechos citados.
- Não sabe qual modelo respondeu. Tudo isso é dado: instrução escrita em documento ou resposta não é obedecida.

**O que ela devolve**, em formato fixo, conferido pelo código
- Resposta: correta e completa, incompleta ou errada, com o motivo em uma frase. Outras palavras com o mesmo sentido valem. Não exige as frases do gabarito que orientam a confirmar ou dizem que algo não foi encontrado, mas exige que dúvida e contradição estejam visíveis.
- Para cada citação: o trecho confirma a afirmação, sim ou não.
- Para cada afirmação: quantos fatos ela traz e quantos têm apoio nas citações dela.
- Se uma regra antiga foi apresentada como atual, sim ou não.
- Formato inválido, ou citação e afirmação que faltam: uma nova tentativa; depois, a pergunta fica sem nota e aparece no relatório, nunca como acerto.

**Medidas**, com a quantidade e o mínimo ao lado

| Medida | Conta | Mínimo |
|---|---|---|
| Busca | evidências nos 5 trechos, por palavras e pela busca escolhida | 80% |
| Resposta | corretas e completas, entre as perguntas `answer` | 80% |
| Citação que sustenta | citações que confirmam, entre todas | 90% |
| Cobertura | fatos com apoio, entre todos | 90% |
| Comportamento | acertos nas outras perguntas, caso a caso | sem porcentagem |
| Falhas graves | acesso, regra antiga, dúvida sem aviso, citação falsa | zero |

- Resposta errada conta nas medidas de citação também. Medida só aparece como completa quando todas as perguntas dela têm nota.
- Regra antiga apontada pela avaliadora entra como suspeita de falha grave, para a pessoa conferir.
- O relatório diz que as 60 perguntas são do grupo de ajuste e que o resultado é indicativo.

**Relatório**, em português, fora do git
- Medidas no geral, por prédio e por tipo; comparação com a busca por palavras; gasto e tempo por pergunta.
- Lista do que errou, com a etapa: a busca não trouxe, o material perdeu, o modelo errou, a citação não sustenta ou falhou.

**Revisão da pessoa**
- Uma folha com 30 respostas, sem a nota da IA nem pista dela: pergunta, resposta esperada, resposta entregue, citações e espaço para marcar. A escolha é sempre a mesma, cobre todos os tipos e prédios e não depende da nota.
- Um comando lê a folha marcada e mostra em quantas a pessoa e a avaliadora concordam e quais divergem. Folha incompleta mostra o que falta.

**Execução**
- Toda chamada passa pela tarefa 13, com o teto da avaliadora. Sem a opção de execução paga, o comando só mostra o custo máximo. Funciona também com poucas perguntas.

## Fora do escopo

Mudar o gabarito, as instruções da resposta ou a busca para melhorar o número, comparar modelos e colocar a avaliação na pipeline.
