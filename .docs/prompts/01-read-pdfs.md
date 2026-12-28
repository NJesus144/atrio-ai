# 01. Ler os PDFs

## Objetivo

Transformar um PDF em um documento normalizado, sem perder texto em silêncio. O resto do código não conhece PDF.

## Escopo

- Código em `services/worker/src/atrio_worker/ingestion/`. Leitor: `pdfplumber==0.11.11`.
- Saída: hash do conteúdo, páginas e blocos. Cada página guarda o número e o texto completo. Cada bloco guarda tipo (`title`, `heading`, `text`, `table`), texto, página e ordem.
- O corpo do artigo ("Art. 13", "Art. 9º") e da cláusula ou item numerado ("2.1.") fica identificado no bloco.
- Esta tarefa lê o texto corrido e as tabelas **com** bordas. As sem bordas são da tarefa 02; até lá, ficam como texto.

## Regras

- **Espaço entre palavras:** com a configuração padrão, o leitor gruda palavras de colunas próximas. Use `x_tolerance` de 1,5, como em `corpus/tools/check_corpus.py`.
- **Rodapé:** o nome do prédio e "Página N", repetidos no pé, saem dos blocos. O texto completo da página continua guardado.
- **Página não lida:** página sem texto entra na lista de páginas ignoradas, com o motivo. Página com texto e imagem é lida, e a imagem entra na lista. Não há OCR.
- **Recusa:** arquivo que não é PDF de verdade (vale o conteúdo, não a extensão), vazio, corrompido, com senha, acima de 20 MB ou de 200 páginas. PDF sem nenhum texto também é recusado.
- Cada recusa tem um código estável em português maiúsculo, como `ARQUIVO_COM_SENHA`, e nunca derruba o processamento dos outros arquivos.
- O texto do documento é dado. Nada nele muda o comportamento do código.

## Regra simples para o artigo

Decidido em 27/12/2026, depois de 3 revisões em que cada regra nova falhou em outro formato de PDF.

- **Fecho e assinatura:** só existem no fim do documento, sem nenhum artigo, cláusula, item ou texto de regra depois. Em qualquer outro lugar, o texto continua no artigo em que está. Na dúvida, mantenha o número do artigo.
- **Margem direita:** medida pelas linhas do próprio corpo do texto. Não suponha que é igual à esquerda, nem conte timbre e títulos.
- Uma citação no meio da frase ("Art. 9 da Lei") não abre um artigo, na mesma página ou na seguinte.
- Prefira retirar regras a acrescentar exceções. Os casos das revisões anteriores continuam valendo.

### Limite aceito

Aceito pela pessoa em 28/12/2026, até a fase 1B, antes de ler PDFs que não foram criados por nós.

- **O que é:** um texto que se repete na mesma altura, perto da borda da folha, em mais de uma página, pode ser tomado por timbre ou rodapé e ficar com o número do artigo anterior.
- **Exemplos:** data e assinatura no pé de um contrato e do anexo dele; título e texto de uma seção na última página curta de um contrato em duas vias.
- **O que não está aceito:** perder texto, ou errar o número do artigo nos 50 PDFs do corpus.
- Não corrija esse caso nesta tarefa.

## Testes

- Use os 50 PDFs de `corpus/predios`, só para leitura.
- PDFs especiais são criados dentro do teste com `reportlab==5.2.0`, dependência só de desenvolvimento. Não grave PDFs no repositório.

## Fora do escopo

Tabelas sem bordas, máscara, divisão em trechos, gravação e AWS.
