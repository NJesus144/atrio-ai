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
- Margem interna da célula, aceito pela pessoa em 28/12/2026: a marca é garantida quando as margens dos dois lados somam até 12 pt. Com margens maiores, parte das partidas sai sem marca, sobretudo em texto centralizado.
- Com margens menores que 6 pt, ou em célula com parágrafo recuado, uma quebra comum com alguma sobra pode ganhar a marca à toa. A sobra para a marca sumir é de uma letra + 12 pt - (soma das margens), e até 8 pt a mais com recuo. Com margens muito desiguais (12 e 0 pt), o excesso chega a 12 pt.

## Fora do escopo

Corrigir a palavra, usar IA e mudar a leitura das tabelas sem bordas.
