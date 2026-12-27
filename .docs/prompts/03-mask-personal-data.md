# 03. Mascarar dados pessoais

## Objetivo

Trocar CPF, telefone e e-mail por uma marca antes de o texto ser salvo, enviado à IA ou registrado. A API usará a mesma regra na pergunta do usuário.

## Escopo

- A regra fica em `contracts/privacy/`, com os padrões e os casos em `cases.json`. API e worker leem os mesmos arquivos; nenhum guarda cópia.
- Uma função em `services/worker` e outra em `services/api`, testadas com os mesmos casos.
- Os padrões precisam ter o mesmo resultado em Python e em JavaScript. Cuidado com `\d`, `\w`, `\b` e `$`, que mudam entre as duas.
- Atualize a tabela do `contracts/README.md`.

## Regras

| Dado | O que mascarar | Marca |
|---|---|---|
| CPF | Com pontuação, mesmo com dígito verificador inválido | `[CPF]` |
| Telefone | Com DDD ou `+55`; celular e fixo com hífen | `[telefone]` |
| E-mail | Qualquer endereço; a pontuação ao redor fica | `[e-mail]` |
| 11 dígitos seguidos, sem pontuação | Pode ser CPF ou celular | `[número pessoal]` |

- Não mascarar: CNPJ, valores em reais, datas, horários, CEP, número de apólice e de contrato.
- Mascarar duas vezes dá o mesmo resultado.
- Nomes e endereços **não** são mascarados. É um limite conhecido do plano; não tente resolver.
- Os padrões não podem ficar lentos com texto longo ou feito para travar a busca.

## Testes

- Dados sempre inventados. E-mails só em domínios como `example.com`, por causa de `scripts/checks/scan_secrets.py`.

## Fora do escopo

Ligar a máscara às rotas da API e ao processamento dos documentos. O processamento é da tarefa 05.
