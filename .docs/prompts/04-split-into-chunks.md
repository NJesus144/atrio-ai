# 04. Dividir em trechos

## Objetivo

Dividir o documento em trechos que façam sentido sozinhos e apontem a página certa.

## Regras

- **Divisão:** um artigo, cláusula ou item numerado por trecho. Onde não houver numeração, um trecho por seção. O que vem antes da primeira seção também vira trecho.
- **Sem mistura:** um trecho nunca junta artigos, seções ou documentos diferentes.
- **Tamanho:** até 2.000 caracteres. Acima disso, corta entre parágrafos e, se preciso, entre frases. O valor fica na configuração.
- **Tabela:** nunca corta uma linha ao meio. Se precisar dividir, repete o cabeçalho. O trecho guarda também o texto original da tabela.
- **Página:** cada parte do texto guarda a sua página. Um artigo que atravessa duas páginas cita as duas, e cada parte sabe de qual veio.
- **Cada trecho guarda:** documento, prédio, tipo de documento, título do documento, caminho da seção, número do artigo, páginas, ordem e texto.
- **Dois textos:** o original, usado na citação, e o enriquecido com título e seção, usado depois na busca. Permissão e vigência não entram em nenhum dos dois, porque mudam sem o texto mudar.
- **Código do trecho:** o mesmo documento, com o mesmo conteúdo e a mesma configuração, gera sempre os mesmos códigos.
- **Marca de dúvida** da tabela e páginas ignoradas acompanham o resultado.

## Regra simples para os títulos

Decidido em 28/12/2026, depois de 3 revisões:

- **Na dúvida, o trecho fica sem o título.** Um caminho incompleto é aceito; um caminho com título de outro artigo, cláusula ou seção, não.
- **Número sozinho na linha** ("Art. 1º", "Cláusula 1") se junta ao assunto logo abaixo, e o texto do artigo mantém o número.

**Limite aceito:** quando a primeira frase do parágrafo é curta e a seguinte tem quase o tamanho do limite, a segunda pode ser cortada entre palavras. Nenhum texto se perde.

**Títulos seguidos, sem texto entre eles:** entre os que não têm número nem nível ("Bloco A", "Bloco B"), fica só o mais próximo do texto. "Regras de uso" seguido de "Piscina" fica só com "Piscina", porque a forma é a mesma.

**Ponto final, decidido em 28/12/2026:** depois dessa correção, outro formato de título que saia errado no caminho da seção é registrado como limite, para medir na fase 1B, e não reprova a tarefa. Continuam reprovando: título errado no corpus, texto perdido, página errada, número de artigo errado e trecho acima do limite.

**Limite aceito:** a linha de um título sem texto continua no texto do trecho seguinte, para nada se perder.

## Testes

- As evidências de `eval/golden/*.json` servem para conferir que nada se perdeu. Elas são usadas só no teste, nunca no código.

## Fora do escopo

Vetores, busca, leitura de um trecho maior ao redor do menor, e comparação de tamanhos. As comparações são da fase 1B.
