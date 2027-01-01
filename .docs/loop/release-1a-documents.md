# release/1a-documents

Código final verificado: secrets, corpus, terraform, worker e api passaram.

## Concluídas
- **01-read-pdfs** Ler os PDFs — 1 revisão(ões), 0 falha(s) na verificação
  - dd66876 feat(ingestion): read PDFs into pages and blocks and refuse bad files
- **02-read-borderless-tables** Ler tabelas sem bordas — 2 revisão(ões), 0 falha(s) na verificação
  - 7d62c0c feat(ingestion): record row pages, source text, doubts and refusals of tables
  - faa8d58 feat(ingestion): read borderless tables by position and mark uncertain readings
- **03-mask-personal-data** Mascarar dados pessoais — 1 revisão(ões), 0 falha(s) na verificação
  - c41be55 feat(contracts): define personal data masking rules
  - a86cce7 feat(worker): mask personal data
  - ff88bce feat(api): mask personal data
- **04-split-into-chunks** Dividir em trechos — 2 revisão(ões), 0 falha(s) na verificação
  - b760a0d feat(ingestion): mark repeated blocks and keep the article under a lone number
  - c160b61 feat(ingestion): add chunk size limit to the worker configuration
  - 3ec39b6 feat(ingestion): split documents into chunks by article and section
- **05-publish-and-delete** Liberar e excluir documentos — 2 revisão(ões), 0 falha(s) na verificação
  - 5353382 test(ingestion): read each corpus file once for the whole suite
  - 59a40e9 feat(privacy): find the position of each personal datum
  - 46f26dc feat(ingestion): keep line breaks of blocks and silence the reader logs
  - 452fab4 feat(ingestion): mask documents, including data split between lines, cells and pages
  - 5d1010e feat(ingestion): publish, replace and delete documents
  - 3a200b6 feat(ingestion): add local command with a quality report
- **06-allow-resubmission** Permitir reenvio depois da remoção — 1 revisão(ões), 0 falha(s) na verificação
  - c8255d8 feat(ingestion): allow resubmission after a deletion is fully purged
- **07-flag-split-words** Avisar palavra partida em tabelas com bordas — 3 revisão(ões), 0 falha(s) na verificação
  - aff9cba feat(ingestion): flag split words in bordered tables
- **08-mask-mobile-without-area-code** Mascarar celular sem DDD — 2 revisão(ões), 0 falha(s) na verificação
  - cae1cb0 feat(privacy): mask mobile numbers without area code
  - dbd468b feat(ingestion): mask split mobile numbers without area code and keep neighbour values

## Não entregues
Nenhuma.

## Leia o código antes do merge
- **03-mask-personal-data** Mascarar dados pessoais (risco alto)
- **05-publish-and-delete** Liberar e excluir documentos (risco alto)
- **06-allow-resubmission** Permitir reenvio depois da remoção (risco alto)
- **08-mask-mobile-without-area-code** Mascarar celular sem DDD (risco alto)

## Teste no app
### Ler os PDFs
- [ ] QUANDO os 50 PDFs do corpus são lidos, ENTÃO as 74 páginas têm texto e nenhuma é ignorada
- [ ] QUANDO uma página é lida, ENTÃO toda palavra dela está em algum bloco, menos o rodapé
- [ ] QUANDO o PDF tem uma tabela com bordas, ENTÃO linhas e colunas são iguais às do texto de origem, nas 5 do corpus
- [ ] QUANDO uma página não tem texto, ENTÃO ela aparece na lista de páginas ignoradas, com o motivo
- [ ] QUANDO uma página tem texto e imagem, ENTÃO o texto é lido e a imagem é avisada
- [ ] QUANDO o arquivo tem senha, está vazio, corrompido, não é PDF, não tem texto ou passa do limite, ENTÃO é recusado com um código próprio, e o arquivo seguinte é lido normalmente

### Ler tabelas sem bordas
- [ ] QUANDO as 10 tabelas sem bordas do corpus são lidas, ENTÃO todas as células são iguais às do texto de origem
- [ ] QUANDO os 50 PDFs são lidos, ENTÃO são encontradas exatamente 15 tabelas, sem nenhuma falsa
- [ ] QUANDO a tabela criada no teste tem outras larguras, fonte e textos, ENTÃO ela também é lida certo
- [ ] QUANDO a tabela continua na página seguinte, ENTÃO vira uma só, e cada linha guarda a sua página
- [ ] QUANDO a leitura é duvidosa, ENTÃO a tabela recebe a marca com o motivo, e o texto original é mantido

### Mascarar dados pessoais
- [ ] QUANDO o texto tem CPF, telefone ou e-mail, ENTÃO cada um vira a sua marca, com o mesmo resultado na API e no worker
- [ ] QUANDO o texto tem 11 dígitos seguidos, ENTÃO eles viram [número pessoal]
- [ ] QUANDO o texto tem CNPJ, valor, data, horário, CEP ou número de apólice, ENTÃO nada muda
- [ ] QUANDO as evidências das 60 perguntas passam pela máscara, ENTÃO nenhuma muda
- [ ] QUANDO a máscara é aplicada duas vezes, ENTÃO o resultado é igual ao da primeira
- [ ] QUANDO o texto é longo ou feito para travar a busca, ENTÃO a máscara termina em menos de 1 segundo para 100 mil caracteres

### Dividir em trechos
- [ ] QUANDO os 50 documentos são divididos, ENTÃO todo o texto dos blocos está em algum trecho
- [ ] QUANDO se procuram os 86 trechos de evidência das 60 perguntas, ENTÃO cada um está inteiro em um trecho que aponta a página certa
- [ ] QUANDO um artigo atravessa duas páginas, ENTÃO o trecho cita as duas e sabe qual parte veio de cada uma
- [ ] QUANDO um artigo passa de 2.000 caracteres, ENTÃO é dividido entre parágrafos ou frases, e nenhum trecho passa do limite
- [ ] QUANDO uma tabela é dividida, ENTÃO nenhuma linha é cortada e o cabeçalho se repete
- [ ] QUANDO dois artigos são curtos, ENTÃO continuam em trechos separados
- [ ] QUANDO o mesmo documento é dividido duas vezes, ENTÃO os códigos dos trechos são iguais

### Liberar e excluir documentos
- [ ] QUANDO o comando local processa o corpus, ENTÃO os 50 documentos são liberados e o relatório é gravado
- [ ] QUANDO o mesmo comando roda de novo sobre o mesmo acervo, ENTÃO nada muda
- [ ] QUANDO o mesmo conteúdo é enviado para outro prédio, ENTÃO vira outro documento, com o próprio acesso
- [ ] QUANDO o documento não tem prédio, não tem tipo ou tem tipo desconhecido, ENTÃO fica bloqueado e nenhum perfil o lê
- [ ] QUANDO uma etapa falha ao trocar a versão, ENTÃO a versão anterior continua inteira e disponível
- [ ] QUANDO um documento é excluído, ENTÃO some das leituras na hora e não volta depois de restaurar uma cópia antiga
- [ ] QUANDO passam 30 dias da exclusão, ENTÃO todas as versões, textos e trechos são apagados; antes disso, a exclusão pode ser desfeita
- [ ] QUANDO as atas restritas são liberadas, ENTÃO nenhum CPF, telefone ou e-mail aparece em trechos, blocos, relatório ou registros

### Permitir reenvio depois da remoção
- [ ] QUANDO um documento excluído é reenviado antes da remoção definitiva, ENTÃO fica bloqueado, também com outro nome no mesmo prédio
- [ ] QUANDO é reenviado depois da remoção definitiva, ENTÃO entra como documento novo, só com o tipo e o acesso do novo envio
- [ ] QUANDO a remoção falha no meio, ENTÃO o reenvio continua bloqueado até ela terminar
- [ ] QUANDO uma cópia antiga é restaurada depois do reenvio, ENTÃO nada do documento excluído volta, e o documento novo continua no ar
- [ ] QUANDO o documento reenviado é excluído de novo, ENTÃO some na hora, e os 30 dias contam da nova exclusão

### Avisar palavra partida em tabelas com bordas
- [ ] QUANDO uma palavra, data ou código maior que a coluna é quebrado em duas linhas da célula, ENTÃO a tabela com bordas recebe a marca com o motivo, no cabeçalho e nas linhas
- [ ] QUANDO a célula quebra entre palavras e sobra espaço na coluna, ENTÃO a tabela não ganha marca
- [ ] QUANDO os 50 PDFs são lidos, ENTÃO as 15 tabelas continuam iguais e sem dúvida
- [ ] QUANDO a tabela recebe a marca, ENTÃO o texto lido não muda, o documento é liberado e o relatório mostra a tabela com o motivo

### Mascarar celular sem DDD
- [ ] QUANDO um texto traz celular sem DDD com hífen, como 98888-7777, ENTÃO a API e o worker o trocam por [telefone], com a mesma regra de contracts/privacy
- [ ] QUANDO o número com essa forma faz parte de data, valor, CNPJ, CEP, apólice ou contrato, ENTÃO ele continua como está
- [ ] QUANDO o texto traz fixo sem DDD, como 3333-4444, ou um período, como 2025-2026, ENTÃO ele continua como está
- [ ] QUANDO o celular tem DDD, ENTÃO o resultado é o mesmo de antes, com uma só marca
- [ ] QUANDO os 50 PDFs são processados, ENTÃO os trechos e as contagens da máscara são iguais aos de antes
