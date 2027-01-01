# 02. Ler tabelas sem bordas

## Objetivo

Ler tabelas sem bordas, inclusive com texto quebrado na célula e colunas muito próximas, mantendo linhas e colunas certas.

## Contexto

O corpus tem 15 tabelas: 5 com bordas, 5 sem bordas com texto quebrado e 5 sem bordas com colunas próximas. Uma sondagem leu as 10 sem bordas sem erro usando só a posição das palavras:

- **colunas:** posições de início que se repetem em todas as linhas da tabela;
- **linhas:** a distância vertical dentro de uma célula é menor que a distância entre duas linhas.

A sondagem também criou tabelas falsas em textos comuns. Evitar isso faz parte da tarefa. O método acima é um ponto de partida, não uma obrigação.

## Regras

- A tabela vira um bloco `table` com cabeçalho, linhas e colunas. Bloco de texto e bloco de tabela não repetem o mesmo conteúdo.
- O bloco da tabela guarda também o texto original daquela região da página.
- Tabela com leitura duvidosa recebe uma marca e o motivo, para conferência humana. Exemplo: número de células diferente do cabeçalho.
- Tabela que continua na página seguinte, com o cabeçalho repetido, é uma tabela só. Cada linha guarda a sua página.
- Nenhum nome de prédio, documento, cabeçalho ou valor do corpus aparece no código.

## Correção final

Decidido em 28/12/2026, depois de 3 revisões. O que falta é só um aviso:

- Palavra, data ou código maior que a coluna, quebrado em duas linhas, recebe a marca de dúvida com o motivo. Vale no cabeçalho e nas linhas, com letras ou números. Não é preciso adivinhar o texto inteiro.
- A mudança só acrescenta marcas. As células, as linhas e as colunas lidas continuam iguais às da versão anterior.

**Limite aceito até a fase 1B:** tabela de duas colunas sem cabeçalho destacado fica como texto, com o aviso e o motivo, porque se confunde com uma lista de rótulo e valor.

## Testes

- O resultado esperado de cada tabela está em `corpus/predios/*/fontes/*.md`, entre `::tabela` e `::fim`. Compare célula por célula. O código de produção não lê essa pasta.
- Para provar que a regra não serve só para o corpus, crie no teste, com `reportlab`, tabelas com outras larguras, fontes e textos.

## Fora do escopo

Gráficos, imagens, Docling e OCR.
