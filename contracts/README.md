# Regras compartilhadas

Única fonte das regras que a API (TypeScript) e o worker (Python) precisam aplicar igual. Os dois leem estes arquivos; nenhum tem uma cópia.

| Pasta | O que define |
|---|---|
| `access` | Quais tipos de documento cada perfil lê, e em quais prédios |
| `questions` | Formato da pergunta enviada e da mensagem na fila |
| `logging` | O que um registro técnico pode conter |

Em cada pasta, `cases.json` traz exemplos com o resultado esperado. Os testes das duas linguagens usam os mesmos exemplos.

- O que não está liberado em `access/policy.json` fica bloqueado.
- O primeiro e o último dia de um vínculo contam como dias com acesso.
- Os perfis e tipos de documento usam os mesmos códigos de `corpus/`.
- As expressões terminam em `(?![\s\S])`, e não em `$`, porque o `$` do Python aceita uma quebra de linha no fim.
