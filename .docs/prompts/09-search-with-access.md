# 09. Busca com acesso

## Objetivo

Receber uma pergunta e devolver até 5 trechos dos documentos que a pessoa pode ler hoje.

## Escopo

- Tudo no worker, em memória, sobre o acervo já liberado (`Library`).
- Busca por palavras, atrás de uma interface pequena: na próxima etapa entra outra busca, por significado, sem mudar quem a usa.
- Pode entrar uma biblioteca leve que reduz palavras em português à raiz, com versão travada. Nenhum modelo de IA.

## Regras

**Pergunta**
- O formato sai de `contracts/questions`, e a máscara, de `contracts/privacy`. A máscara vem antes da busca.

**Acesso**
- O filtro vem antes da busca: o que a pessoa não pode ler não é comparado, não entra na contagem de palavras e não muda a ordem do resultado.
- Vale o registro atual do documento (`Library`), nunca o tipo guardado no trecho.
- A data vem de fora, para poder ser testada.
- Prédio proibido e prédio inexistente dão o mesmo resultado, sem indicar que algo existe.

**Resultado**
- Os melhores primeiro, no máximo 5, sem repetir. Empate tem ordem fixa. Nenhuma palavra em comum: lista vazia.
- Acento, maiúscula e variação da palavra não atrapalham: "animal" encontra "animais".
- Cada trecho mantém documento, prédio, página e texto original.

**Registros técnicos**
- Só por `atrio_worker.logging`, sem pergunta, texto nem título.

## Fora do escopo

Vetores, AWS, reranker, reescrita da pergunta, perguntas de continuação e ajuste para acertar perguntas do gabarito. A qualidade é só medida, na tarefa 12.
