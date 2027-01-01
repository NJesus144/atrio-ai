# 08. Mascarar celular sem DDD

## Objetivo

Celular escrito sem DDD, como `98888-7777`, vira `[telefone]`, na pergunta (API) e no documento (worker). Decidido em 28/12/2026.

## Regras

- **Formato:** 5 dígitos começados em 9, hífen e 4 dígitos, sem outro número colado. Valem os mesmos tipos de hífen e os espaços ao redor dele que a regra atual aceita com DDD.
- **Um só lugar:** a regra entra em `contracts/privacy`, usada pela API e pelo worker. Nada dela é copiado no código. Valem as restrições de `contracts/README.md` para os padrões.
- **Fica como está:** data, valor, horário, CNPJ, CEP, apólice e contrato, e o número que faz parte de um deles.
- **Celular com DDD** continua com uma só marca, que inclui o DDD.
- No documento, vale também para o celular partido entre linhas, células, blocos ou páginas, no que a ingestão já alcança com DDD.
- O tempo da máscara em textos longos não piora de forma perceptível.

## Exemplos que mudam

Os casos de `contracts/privacy/cases.json` que hoje mantêm `98888-7777` por falta de DDD mudam. Os que o mantêm por fazer parte de outro número continuam iguais. Cada caso alterado é listado na entrega, com o motivo.

## Limites, para medir na fase 1B

- Fixo sem DDD (`3333-4444`) continua visível, porque se confunde com contrato e período.
- Celular sem DDD e sem hífen (`988887777`, `98888 7777`) continua visível.
- Um código solto com a forma exata de celular é mascarado.

`contracts/README.md` descreve a regra e os limites novos.

## Fora do escopo

Fixo sem DDD, nomes, endereços e outros formatos.
