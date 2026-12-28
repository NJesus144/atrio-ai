# 07. Avisar palavra partida em tabelas com bordas

## Objetivo

Uma palavra, data ou código maior que a coluna, quebrado em duas linhas da célula, recebe a marca de dúvida, como já acontece nas tabelas sem bordas. Decidido em 28/12/2026.

## Regras

- **Só avisa:** as células, as linhas, as colunas, as páginas e o texto lido não mudam. O sistema não tenta juntar a palavra.
- **Onde vale:** cabeçalho e linhas, com letras ou números, na primeira página e na continuação.
- **Mesma regra das tabelas sem bordas:** o critério fica num só lugar, usado pelas duas.
- **Quebra comum entre palavras,** com espaço de sobra na coluna, não ganha marca.
- O documento continua liberado, e a tabela aparece no relatório em "Tabelas para conferir", com o motivo.
- As 5 tabelas com bordas do corpus continuam sem dúvida.

## Limites aceitos, para medir na fase 1B

- Duas palavras que enchem a largura da coluna podem ganhar a marca à toa.
- Quebra entre minúscula e maiúscula ("WhatsAppGrupo") sai sem marca.

## Fora do escopo

Corrigir a palavra, usar IA e mudar a leitura das tabelas sem bordas.
