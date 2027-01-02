# 15. Resposta com o Haiku

## Objetivo

Ligar o Claude Haiku 5.5 à interface `Model` e responder às perguntas do gabarito com a busca escolhida na tarefa 14.

## Escopo

- Biblioteca oficial `anthropic`, com versão travada. Nos testes, sempre simulada.
- Conferência de citação, saídas, avisos e textos fixos continuam os da tarefa 11.

## Regras

**Chamada**
- Modelo `claude-haiku-5-5`. As instruções vão em `system`; a pergunta e os trechos, na mensagem da pessoa.
- Esforço `medium`, escrito no pedido. Sem `temperature`, `top_p`, `top_k` nem começo de resposta pronto: o modelo recusa.
- O pensamento conta no máximo de saída: 8.000 tokens por chamada, na configuração.
- A resposta é lida pelo tipo de cada bloco, não pela posição. Recusa do modelo, corte por tamanho e resposta sem texto são falha do modelo.
- No máximo 2 chamadas por pergunta, como hoje, sem repetição feita pela biblioteca. Toda chamada passa pela tarefa 13.

**Execução**
- Um comando responde às perguntas indicadas pelo código ou a todas. Antes, mostra quantas faltam e o custo máximo. Sem a opção de execução paga, só mostra.
- Usa a busca escolhida pela regra da tarefa 14. Se nenhuma foi escolhida, não chama o modelo e explica.
- Se parar no meio, a execução seguinte continua, sem cobrar de novo o que já foi respondido.
- Problema do serviço, como rede ou excesso de uso, aparece separado de resposta ruim: a pergunta fica pendente e não conta como erro de qualidade.

**O que fica guardado**, na pasta da tarefa 13
- Por pergunta: saída entregue, citações, material enviado, código de erro de cada tentativa, tokens, custo e tempo.
- As falhas graves da tarefa 12 são conferidas também com o modelo real e fazem o comando terminar com erro.

**Registros técnicos**
- Só por `atrio_worker.logging`, sem pergunta, resposta nem trecho. Campo novo entra em `contracts/logging`, com casos.

**O que já existe**
- O teste completo com modelo simulado continua funcionando, sem chave e sem rede.

## Fora do escopo

Mudar as instruções para acertar perguntas do gabarito, Haiku 4.5 no Bedrock, cache de pedido, streaming, fila e avaliação da qualidade.
