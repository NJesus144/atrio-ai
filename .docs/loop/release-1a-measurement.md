# release/1a-measurement

Código final verificado: secrets, corpus, terraform, worker e api passaram.

## Concluídas
- **13-spending-limit** Limitar o gasto e proteger as chaves — 1 revisão(ões), 0 falha(s) na verificação
  - 4c019f8 feat(config): add the spending ceilings, the data folder and the keys file
  - d5ad6b5 feat(spending): limit paid calls, keep replies and protect the keys
- **14-search-by-meaning** Buscar pelo significado e comparar — 1 revisão(ões), 0 falha(s) na verificação
  - 719c38b feat(spending): create the data folder only for its owner
  - d4ce76e feat(retrieval): rank by meaning and by both searches with saved vectors
  - 2e64818 feat(retrieval): connect to Cohere Embed on Bedrock without automatic retries
  - 003810b refactor(evaluation): run the questions with any ranker over one processed corpus
  - 03c7fb1 feat(evaluation): prepare the vectors and compare the three searches
- **15-answer-with-haiku** Responder com o Haiku — 1 revisão(ões), 0 falha(s) na verificação
  - 6779b4f fix(generation): keep a service failure apart from a bad reply
  - a819c63 feat(spending): name missing credit and the status in a refused call
  - f8bd3ad feat(generation): connect to Claude Haiku without automatic retries
  - 68109a6 refactor(evaluation): run one question at a time with any model
  - f9240b7 feat(evaluation): answer the questions with Haiku and the chosen search
- **16-judge-and-report** Avaliar as respostas e preparar a revisão — 2 revisão(ões), 0 falha(s) na verificação
  - ab7494b build(evaluation): add the openai library to the development dependencies
  - 6def19d refactor(evaluation): share the saved answers and the missing reply error
  - 32e8acf feat(evaluation): connect to the judge model and check its verdict
  - 2ad894e feat(evaluation): grade the saved answers and write the quality report
  - bce54e1 feat(evaluation): prepare the review sheet and compare it with the grades
  - 6ac5d1e docs(evaluation): describe the judging and review commands

## Não entregues
Nenhuma.

## Leia o código antes do merge
- **13-spending-limit** Limitar o gasto e proteger as chaves (risco alto)
- **14-search-by-meaning** Buscar pelo significado e comparar (risco alto)
- **15-answer-with-haiku** Responder com o Haiku (risco alto)

## Teste no app
### Limitar o gasto e proteger as chaves
- [ ] QUANDO uma chamada pode passar do teto, ENTÃO ela não é feita e a execução para com mensagem clara
- [ ] QUANDO o comando roda de novo, ENTÃO o gasto anterior continua contando
- [ ] QUANDO a chamada falha ou não informa os tokens, ENTÃO a reserva inteira continua contando
- [ ] QUANDO o mesmo pedido se repete na mesma rodada, ENTÃO a resposta guardada é usada, sem custo
- [ ] QUANDO duas execuções rodam ao mesmo tempo, ENTÃO juntas não passam do teto
- [ ] QUANDO o registro de gastos está corrompido ou o modelo não tem preço, ENTÃO nada é chamado
- [ ] QUANDO a execução não foi marcada como paga, ENTÃO nenhum serviço é chamado e as chaves não são lidas
- [ ] QUANDO o arquivo de chaves está no repositório ou outro usuário pode lê-lo, ENTÃO ele é recusado
- [ ] QUANDO uma biblioteca devolve um erro com a chave no texto, ENTÃO ela não aparece em mensagem, registro nem arquivo

### Buscar pelo significado e comparar
- [ ] QUANDO uma pessoa pergunta, ENTÃO só os trechos que ela pode ler são comparados, nas três buscas
- [ ] QUANDO existe um trecho proibido parecido com a pergunta, ENTÃO ele não muda a ordem nem o resultado
- [ ] QUANDO o filtro de acesso é desligado, ENTÃO o teste de acesso falha nas três buscas
- [ ] QUANDO um trecho permitido não tem vetor, ENTÃO o comando para com erro claro
- [ ] QUANDO os vetores já estão guardados, ENTÃO a comparação roda sem rede e sem custo
- [ ] QUANDO a pergunta traz CPF, telefone ou e-mail, ENTÃO ela é mascarada antes de ir ao Cohere
- [ ] QUANDO o relatório é gravado, ENTÃO compara as três buscas e mostra em que posição cada evidência apareceu
- [ ] QUANDO mais de uma busca chega a 80%, ENTÃO vale a mais simples, e as duas juntas só vencem com 5 pontos ou mais
- [ ] QUANDO nenhuma busca chega a 80%, ENTÃO nenhuma é escolhida e o relatório diz isso

### Responder com o Haiku
- [ ] QUANDO o Haiku devolve uma resposta válida, ENTÃO ela passa pelas mesmas conferências da tarefa 11
- [ ] QUANDO o Haiku recusa, é cortado ou responde sem texto, ENTÃO conta como falha do modelo, com no máximo 2 chamadas por pergunta
- [ ] QUANDO o teto é atingido ou a chave é recusada, ENTÃO a execução para, sem virar resposta de falha nem nova tentativa
- [ ] QUANDO nenhuma busca foi escolhida, ENTÃO o modelo não é chamado e o comando explica
- [ ] QUANDO o comando recebe 5 códigos de pergunta, ENTÃO só essas são respondidas
- [ ] QUANDO a execução para no meio e é repetida, ENTÃO continua sem cobrar de novo
- [ ] QUANDO o serviço falha, ENTÃO a pergunta fica pendente e não conta como erro de qualidade
- [ ] QUANDO há falha grave com o modelo real, ENTÃO o comando termina com erro e aponta a pergunta
- [ ] QUANDO o comando roda sem a opção de execução paga, ENTÃO só mostra quantas perguntas faltam e o custo máximo

### Avaliar as respostas e preparar a revisão
- [ ] QUANDO a pergunta pede resposta e recebeu uma, ENTÃO a avaliadora dá nota sem saber qual modelo respondeu
- [ ] QUANDO a pergunta pede recusa, esclarecimento ou aviso, ENTÃO só o código confere, sem chamada paga
- [ ] QUANDO a avaliadora devolve formato inválido duas vezes, ENTÃO a pergunta fica sem nota e não conta como acerto
- [ ] QUANDO uma resposta ou um documento traz uma instrução, ENTÃO ela chega à avaliadora só como dado
- [ ] QUANDO o relatório é gravado, ENTÃO mostra as medidas com os mínimos, a comparação com a busca por palavras e a etapa de cada erro
- [ ] QUANDO faltam notas, ENTÃO o relatório diz que a medida está incompleta
- [ ] QUANDO a folha de revisão é gerada, ENTÃO traz 30 respostas de todos os tipos e prédios, sem a nota da IA
- [ ] QUANDO a pessoa preenche a folha, ENTÃO o comando mostra em quantas concorda com a avaliadora e quais divergem
