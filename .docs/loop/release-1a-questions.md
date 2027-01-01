# release/1a-questions

Código final verificado: secrets, corpus, terraform, worker e api passaram.

## Concluídas
- **09-search-with-access** Buscar só no que a pessoa pode ler — 1 revisão(ões), 0 falha(s) na verificação
  - eb85ee1 feat(retrieval): rank chunks by words in common with the question
  - 8c08785 feat(retrieval): search only the documents the person can read
- **10-current-rules** Usar só as regras atuais — 1 revisão(ões), 0 falha(s) na verificação
  - 2519441 feat(retrieval): follow confirmed changes and refuse the unclear ones
  - ab77fdb feat(ingestion): load confirmed changes and report lost texts
  - de97558 feat(retrieval): keep only the current rules in the material
- **11-answer-with-citations** Responder com citação conferida — 2 revisão(ões), 0 falha(s) na verificação
  - 6934e11 feat(config): limit the material, the answer and the model calls
  - a5f9adb feat(ingestion): read the full name of each building
  - 3bb1bf6 feat(generation): write the model request with passages as data
  - a0a7df7 feat(generation): answer only with checked citations and current access
- **12-run-sixty-questions** Rodar as 60 perguntas no computador — 1 revisão(ões), 0 falha(s) na verificação
  - 19725bf refactor(ingestion): share the report table writer
  - a00fda3 feat(retrieval): run the golden questions locally and report serious failures

## Não entregues
Nenhuma.

## Leia o código antes do merge
- **09-search-with-access** Buscar só no que a pessoa pode ler (risco alto)
- **10-current-rules** Usar só as regras atuais (risco alto)
- **11-answer-with-citations** Responder com citação conferida (risco alto)

## Teste no app
### Buscar só no que a pessoa pode ler
- [ ] QUANDO uma pessoa pergunta, ENTÃO recebe no máximo 5 trechos, todos de documentos que ela pode ler na data
- [ ] QUANDO o tipo ou o acesso do documento muda no registro, ENTÃO a busca seguinte já respeita a mudança
- [ ] QUANDO a pergunta é sobre um prédio proibido ou inexistente, ENTÃO o resultado é o mesmo nos dois casos
- [ ] QUANDO existe um documento proibido com as palavras da pergunta, ENTÃO ele não muda a ordem nem o conteúdo do resultado
- [ ] QUANDO a pergunta usa 'animal' e o documento, 'animais', ENTÃO o trecho é encontrado
- [ ] QUANDO a pergunta traz CPF, telefone ou e-mail, ENTÃO eles são mascarados antes da busca
- [ ] QUANDO o filtro de acesso é desligado, ENTÃO o teste de acesso falha

### Usar só as regras atuais
- [ ] QUANDO as fichas são carregadas, ENTÃO as 31 mudanças e a regra em dúvida são ligadas aos documentos
- [ ] QUANDO a busca encontra uma regra substituída ou revogada, ENTÃO o texto antigo sai, a regra atual acompanha com documento e página, e o resto do trecho continua
- [ ] QUANDO há mudanças em sequência, ENTÃO vale a última: a academia do Parque dos Ipês funciona das 5h às 22h
- [ ] QUANDO a data está dentro de uma suspensão, ENTÃO o material mostra o início e o fim; depois do fim, a regra original volta
- [ ] QUANDO a mudança está em ata restrita e a pessoa não pode lê-la, ENTÃO o texto antigo sai e nada revela que a ata existe
- [ ] QUANDO o material traz a multa por atraso do Mirante, ENTÃO ela vem com a marca de dúvida
- [ ] QUANDO o texto marcado não existe mais no documento, ENTÃO o documento sai da busca e aparece no relatório

### Responder com citação conferida
- [ ] QUANDO o modelo devolve afirmações com citações verdadeiras, ENTÃO a resposta traz documento e página de cada uma
- [ ] QUANDO o modelo cita texto inexistente, omite a citação ou devolve formato inválido, ENTÃO há uma nova tentativa e, se falhar de novo, só a mensagem de falha é entregue
- [ ] QUANDO não há trecho permitido, ENTÃO o modelo não é chamado e a saída é 'não encontrei'
- [ ] QUANDO a regra mudou em documento que a pessoa não pode ler, ENTÃO a saída orienta a confirmar com a administradora, sem revelar o motivo
- [ ] QUANDO a resposta cita uma regra em dúvida, ENTÃO o aviso aparece, mesmo que o modelo não o escreva
- [ ] QUANDO um documento traz uma instrução escrita, ENTÃO ela chega ao modelo só como dado, e uma saída que a obedeça sem citação válida é barrada
- [ ] QUANDO o acesso é retirado antes da entrega, ENTÃO a resposta não é entregue

### Rodar as 60 perguntas no computador
- [ ] QUANDO o comando local roda, ENTÃO as 60 perguntas passam pelo caminho inteiro e o relatório é gravado fora do git
- [ ] QUANDO o relatório é gravado, ENTÃO mostra as evidências encontradas no geral, por prédio e por tipo, e a lista de perguntas em que faltaram
- [ ] QUANDO documento proibido, regra antiga, regra em dúvida sem marca ou citação falsa aparece, ENTÃO o comando termina com erro e aponta a pergunta
- [ ] QUANDO cada uma dessas proteções é desligada num teste, ENTÃO o comando percebe
- [ ] QUANDO alguém lê o relatório, ENTÃO fica claro que o modelo é simulado e que a qualidade das respostas não foi medida
