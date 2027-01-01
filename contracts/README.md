# Regras compartilhadas

Única fonte das regras que a API (TypeScript) e o worker (Python) precisam aplicar igual. Os dois leem estes arquivos; nenhum tem uma cópia.

| Pasta | O que define |
|---|---|
| `access` | Quais tipos de documento cada perfil lê, e em quais prédios |
| `questions` | Formato da pergunta enviada e da mensagem na fila |
| `logging` | O que um registro técnico pode conter |
| `privacy` | Quais dados pessoais são mascarados, e com qual marca |

Em cada pasta, `cases.json` traz exemplos com o resultado esperado. Os testes das duas linguagens usam os mesmos exemplos.

- O que não está liberado em `access/policy.json` fica bloqueado.
- O primeiro e o último dia de um vínculo contam como dias com acesso.
- Os perfis e tipos de documento usam os mesmos códigos de `corpus/`.
- As expressões terminam em `(?![\s\S])`, e não em `$`, porque o `$` do Python aceita uma quebra de linha no fim.
- Em `privacy/patterns.json`, os padrões de `masked` são aplicados na ordem do arquivo. Nos que têm `skip_kept`, o texto que casa com `kept` (data, valor, horário, CNPJ, CEP, apólice e contrato) é lido primeiro e fica como está. Celular e fixo são padrões separados. O celular sem DDD (5 dígitos começados em 9, hífen e 4 dígitos) vem por último e não vale quando há outro número colado, direto ou por ponto, vírgula, barra ou hífen, com uma exceção: outro telefone separado só por barra (`3333-4444/98888-7777`). Ano, como em `2025-0012`, não conta como telefone. Os padrões não usam grupos de captura. Não use `\d`, `\w`, `\s`, `\b` nem `$`: eles mudam entre Python e JavaScript.
- `privacy/stress.json` traz textos que os testes repetem até 100 mil caracteres para medir o tempo da máscara.

Limites conhecidos da máscara:

- Não alcança nomes, endereços, fixo sem DDD e sem `+55` (`3333-4444`), que se confunde com contrato e período, celular sem DDD e sem hífen (`988887777`, `98888 7777`), nem fixo com DDD escrito sem hífen, parênteses ou `+55` (`11 3333 4444`, `1133334444`).
- Não reconhece formatos raros: CPF com ponto, espaço ou só hífens antes do dígito (`123.456.789.00`, `123.456.789 00`, `123-456-789-00`), `1234567890-0`, DDD como em `11:`, `11)`, `[11]` ou `(015 11)` (com hífen, o celular é mascarado e só o DDD fica), celular só com dígitos e zero antes do DDD ou do `55` (`05511988887777`), celular só com dígitos depois de `0055` (`005511988887777`), DDD colado ao 9 e espaço no resto (`119 8888-7777`, `1198888 7777`), e e-mail com o `@` codificado (`%40`).
- Celular sem DDD continua visível quando está colado a outro número (`27/12/2026/98888-7777`, `98888-7777/01`, `98888-7777.2. Multa`), a outro telefone por hífen, ponto ou vírgula (`98888-7777,97777-6666`), a fixo que parece ano, por barra (`2012-3456/98888-7777`), ou logo depois de `R$`.
- Código solto com a forma exata de celular sem DDD é mascarado (`98765-2026`), assim como dois números com hífen entre eles (`95000 - 1200`, `95000 -1200`). O mesmo vale para parte de um contrato ou apólice com espaço ao redor da barra ou do hífen (`Contrato 2024 - 98765-4321`, `Contrato 12 - 2025/98765-4321`) ou com a forma de fixo e celular separados por barra (`Apólice 3234-5678/98765-4321`).
- Apólice ou contrato com a forma exata de CPF ou telefone, ou com 11 dígitos, é mascarado (`12-2024-1050`, `5511988887777`). Com 11 dígitos, hífen e um dígito (`12345678901-2`), não é.
- Sem parênteses e sem `+55`, não são mascarados: fixo começado em 20 com espaço no hífen (`11 2012 - 3456`), que se confunde com mês e ano seguidos de valor; fixo que se confunde com anos (`11 2025-2026`) ou com número de contrato (`11-2025-0012`, `5511-2025-0012`); e celular com a forma de uma data (`11-9-2012-3456`).
- Mês e ano com hífen e número, sem espaço (`12/2026-1500`), são mascarados, porque têm a forma de um telefone.
- CPF, telefone ou 11 dígitos logo depois de `R$` são lidos como valor. Valor com a forma de CPF, longe do `R$` e sem `%` depois (`120.000.000/12`), é mascarado.
- Dado colado a outro número pode escapar, quando o conjunto parece data, horário, centavos ou número de apólice (`52,11 3333-4444`, `52.123.456.789-00`). No sentido contrário, o fim de um valor ou horário pode ser lido como DDD: valor sem `R$` e sem ponto de milhar (`1500,11 98888-7777`), ou horário colado por hífen (`10:30-3333-4444`).
- Na ingestão, o worker também junta o dado partido entre linhas, células, blocos ou páginas. Não alcança número só com dígitos dividido entre células, DDD sem parênteses na célula de cima do telefone, os 11 dígitos partidos antes do último ou dos dois últimos, nem número que continua longe, com texto de outra coluna no meio. Numa tabela, um número de até 2 dígitos ao lado de uma faixa como `3000-4000` é lido como DDD, e a faixa é mascarada.
- Na ingestão, o celular sem DDD partido só é visto quando a quebra está junto do hífen; entre células, ou entre uma célula e o texto ao lado, só depois dele (`98888-` e `7777`). Partido no meio dos dígitos, só quando está sozinho na célula, porque `90010-150` e `3`, ou `9` e `2025-2026`, têm a mesma forma.
