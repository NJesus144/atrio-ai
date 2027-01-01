# 14. Busca por significado

## Objetivo

Buscar trechos pelo significado, com o Cohere Embed v4, e comparar no gabarito três buscas: por palavras, por significado e as duas juntas.

## Escopo

- Atrás da interface `Ranker` que já existe. `Search`, acesso e regras atuais não mudam de comportamento.
- Ligação com o Bedrock por `boto3`, com versão travada e compatível com o acesso de `aws login`. Nos testes, sempre simulada.
- Os vetores ficam só no computador. Nenhum recurso na AWS.

## Regras

**Vetores**
- Chamada em `us-east-2`, com o modelo `us.cohere.embed-v4:0`, que só existe ali pelo perfil dos Estados Unidos.
- Trecho com `search_document` e pergunta com `search_query`; 1.536 números; até 96 textos por chamada; texto grande demais é erro, nunca cortado.
- O texto do trecho é o mesmo `search_text` da busca por palavras. A pergunta vai sempre mascarada.
- Cada vetor é guardado pelo resumo do texto, modelo, dimensão e tipo de entrada. Texto igual não é cobrado de novo.
- Toda chamada passa pela tarefa 13.

**Acesso**
- Só os trechos que a pessoa pode ler são comparados, como hoje. Um trecho proibido não muda a ordem nem o resultado.
- Trecho sem vetor é erro claro: nunca some do resultado em silêncio.

**Ordem**
- Significado: semelhança de cosseno, calculada com todos os trechos permitidos, sem aproximação.
- As duas juntas: soma das posições nas duas listas (Reciprocal Rank Fusion, com constante 60). Nenhum peso é ajustado pelo gabarito.
- Empate tem ordem fixa.

**Comparação**
- Um comando prepara os vetores dos trechos e das 60 perguntas e mostra antes quantos faltam e o custo máximo. Sem a opção de execução paga, só mostra.
- Com os vetores guardados, a comparação roda sem rede e sem custo.
- O relatório mostra, para cada busca, as mesmas medidas de hoje, no geral, por prédio e por tipo, antes e depois das regras atuais, e as falhas graves.
- Mostra também em que posição apareceu cada evidência: 1 a 5, 6 a 30, depois de 30 ou ausente.

**Escolha da busca**, fixada antes dos resultados
- A medida é a parte das evidências nos 5 trechos da busca, média geral, sem arredondar.
- Vale a mais simples que chegar a 80%, nesta ordem: palavras, significado, as duas juntas. As duas juntas só vencem uma mais simples que também chegou a 80% se ganharem 5 pontos ou mais.
- Se nenhuma chegar a 80%, o relatório diz isso e nenhuma é escolhida.
- Busca com falha grave não pode ser escolhida.

## Fora do escopo

S3 Vectors, reranker, reescrita da pergunta, outra divisão dos trechos, Titan e ajuste para acertar perguntas do gabarito.
