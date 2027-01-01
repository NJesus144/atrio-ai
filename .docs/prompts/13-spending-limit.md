# 13. Limite de gasto e chaves

## Objetivo

Uma peça única por onde passa toda chamada paga do worker: confere o teto antes, anota o gasto depois e guarda a resposta para não pagar duas vezes.

## Escopo

- Tudo no worker. Nesta tarefa nenhum serviço é ligado: os testes usam um serviço simulado.
- As tarefas 14, 15 e 16 usam esta peça e não criam outro caminho de gasto.

## Regras

**Tetos**
- Dois, na configuração do worker: US$ 1,00 para respostas e vetores (Haiku e Cohere) e US$ 4,00 para a avaliadora. Valem para a soma de todas as execuções, não para cada uma.
- As contas usam números exatos, nunca `float`.

**Preços**, em dólares por milhão de tokens, conferidos em 01/01/2027, num só lugar

| Modelo | Entrada | Saída |
|---|---|---|
| `us.cohere.embed-v4:0` | 0,12 | não há |
| `claude-haiku-5-5`, até 100 mil tokens de entrada | 0,10 | 0,50 |
| `gpt-6.2-sol`, até 272 mil tokens de entrada | 2,00 | 10,00 |

- Modelo sem preço, ou pedido que pode passar desses tamanhos de entrada, é recusado.

**Antes de cada chamada**
- Reserva o custo máximo: entrada contada por cima (um token por byte do pedido, com folga para o que o serviço acrescenta) mais o máximo de saída do pedido.
- Se o gasto anotado mais a reserva passar do teto, a chamada não é feita.
- A reserva é gravada em disco antes da chamada. Depois, é trocada pelo custo calculado com os tokens informados pelo serviço.
- Falha, corte ou resposta sem a contagem de tokens: a reserva inteira continua contando.
- Cada tentativa é uma chamada, com a sua reserva. Nenhuma biblioteca repete por conta própria.
- Registro de gastos ilegível ou corrompido: nada é chamado. Registro que não existe começa do zero.
- Duas execuções ao mesmo tempo não passam do teto juntas.

**Respostas guardadas**
- A chave é o pedido inteiro, com modelo, parâmetros e número da rodada. Pedido igual devolve a resposta guardada, sem custo. Uma rodada nova repete a chamada de propósito.
- Uma resposta só é guardada depois de recebida por inteiro. Arquivo guardado que não pode ser lido é tratado como erro claro, sem nova cobrança automática.

**Onde fica**
- Gastos, respostas e vetores ficam numa pasta fora do repositório, `~/.local/share/atrio-ai`, que pode ser trocada na configuração. Pasta dentro do repositório é recusada.

**Chaves**
- As da Anthropic e da OpenAI são lidas de um arquivo fora do repositório, `~/.config/atrio-ai/keys.env`, que pode ser trocado na configuração. O arquivo é recusado se estiver dentro do repositório ou se outro usuário do computador puder lê-lo.
- O valor nunca aparece em mensagem de erro, registro, `repr` ou arquivo gravado, nem quando vem dentro do erro de uma biblioteca.
- O acesso à AWS é o temporário da pessoa, pelo caminho normal da biblioteca. O código não guarda nem lê credencial da AWS por conta própria.

**Ligação explícita**
- Sem uma opção de linha de comando que diga que a execução é paga, nenhum serviço é chamado e as chaves nem são lidas. Só funciona com `ATRIO_ENVIRONMENT=local`.
- Um comando mostra o gasto de cada teto e quanto falta, sem chave e sem rede.

**Erros que param tudo**
- Teto atingido, chave recusada e falta de acesso não são falha do modelo: interrompem a execução com mensagem clara. Hoje `Answerer` trata qualquer erro do modelo como falha e tenta de novo; esses não podem cair ali.

## Fora do escopo

Ligação com os serviços, limite por visitante, reserva no DynamoDB e alarmes de gasto, que são das entregas 3 e 4.
