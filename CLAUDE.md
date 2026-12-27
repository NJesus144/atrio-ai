# Átrio AI

Assistente de documentos e dados para administradoras de condomínios.

## AWS

- Não crie, altere nem apague recursos pelo terminal. Escreva Terraform; uma pessoa aprova no GitHub e a pipeline aplica.
- `infra/base` é aplicada só por uma pessoa. Mudanças nas permissões entram ali.
- Leitura na AWS só com acesso temporário liberado pela pessoa.
- Todo recurso tem nome iniciado por `atrio-` e a etiqueta `Projeto = atrio-ai`.
- Antes de propor um recurso, informe o custo parado e o custo por uso.

## Código

- Em inglês: branches, commits, arquivos, pastas, funções, variáveis e testes.
- Em português: textos vistos pelo usuário, documentos do projeto e o conteúdo de `corpus/` e `eval/`.
- Comente só o estritamente necessário: um motivo que o código não mostra. Comentário pode ser em português.
- Commits: `type(scope): what changes`, no imperativo.

## Regras compartilhadas

- `contracts/` é a única fonte das regras usadas pela API e pelo worker. Não copie essas regras no código.
- Mudança em `contracts/access` só com aprovação da pessoa.

## Repositório público

Nenhum segredo, número de conta da AWS, e-mail ou dado pessoal em arquivos, commits ou registros.
