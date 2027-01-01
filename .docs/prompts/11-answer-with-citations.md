# 11. Resposta com citação

## Objetivo

Transformar a pergunta e o material da tarefa 10 em uma resposta conferida pelo código.

## Escopo

- O modelo de IA fica atrás de uma interface. Nesta tarefa só existe a versão simulada, usada nos testes. Nenhuma biblioteca da Anthropic ou da AWS.
- Instruções ao modelo, em português, num arquivo próprio.
- Conferência do que o modelo devolve e montagem da resposta final.

## Regras

**Pedido ao modelo**
- Recebe só a pergunta já mascarada, a data e o material permitido. Nunca recebe o perfil como motivo para liberar algo.
- Os trechos ficam separados das instruções e são tratados como dados. Instrução escrita dentro de um documento não é obedecida.
- As instruções pedem: responder só com o material; mostrar os dois textos quando se contradizem; corrigir premissa falsa; pedir esclarecimento quando a pergunta serve para mais de um assunto ou prédio do material; não dar parecer jurídico.
- Sem nenhum trecho no material, o modelo não é chamado: a saída é "não encontrei".

**Conferência**
- O modelo devolve uma lista de afirmações, cada uma com o trecho e o texto citado.
- O código confere que o trecho foi entregue naquele pedido e que o texto citado está nele. Diferença só de espaço ou quebra de linha é aceita.
- Afirmação sem citação, citação que não existe ou formato inválido: a resposta inteira é recusada e há **uma** nova tentativa. Se falhar de novo, a pessoa recebe a mensagem de falha. Nada não conferido é entregue.
- O código não afirma que a citação sustenta a frase; isso fica para a medição.

**Saídas**

| Situação | Texto |
|---|---|
| Resposta | As afirmações, com documento e página de cada citação |
| Esclarecimento | Uma pergunta fixa, escrita pelo código, com as opções entre as quais a pessoa escolhe |
| Não encontrou | "Não encontrei essa informação nos documentos que você pode consultar." |
| Não pode confirmar | "Não consigo confirmar a regra atual com os documentos que você pode consultar. Confirme com a administradora." |
| Regra antiga | "Por enquanto, consulto só as regras atuais." |
| Falha | "Não consegui montar uma resposta segura agora. Tente de novo." |

- Os textos fixos são escritos pelo código, nunca pelo modelo.
- No esclarecimento, o modelo só indica as opções: trechos do material e, em cada um, poucas palavras copiadas dele que dizem o assunto. O código confere a cópia como nas citações. Quando a dúvida é entre prédios, as opções são os nomes dos prédios, escritos pelo código. Nenhuma frase livre do modelo chega à pessoa.
- Resposta que cita uma regra em dúvida recebe do código, sempre, o aviso: "A validade desta regra está em dúvida. Confirme com a administradora."

**Entrega**
- Antes de entregar, o acesso a todos os documentos do material é conferido de novo, com o registro atual. Se algum não puder mais ser lido, a saída é "não encontrei".
- A resposta guarda os documentos usados.
- Links e HTML vindos do modelo não chegam à resposta.

**Limites**
- Tamanho máximo do material e da resposta, e no máximo 2 chamadas ao modelo por pergunta, na configuração do worker.

**Registros técnicos**
- Só por `atrio_worker.logging`, sem pergunta, resposta nem trecho.

## Fora do escopo

Ligação com o Haiku, custo em dinheiro, streaming, histórico, fila, tela e avaliação da qualidade do texto.
