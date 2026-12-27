# 05. Liberar e excluir documentos

## Objetivo

Juntar as etapas anteriores e controlar o que fica disponível: um documento só aparece inteiro, uma vez, e com acesso definido.

## Escopo

- Ordem: ler, mascarar, dividir e liberar. Nenhum trecho, título, bloco ou texto de página liberado contém CPF, telefone ou e-mail.
- A gravação fica atrás de uma interface, com uma versão em memória usada nos testes e no comando local. As versões para S3, DynamoDB e S3 Vectors ficam para as próximas entregas. Não adicione biblioteca da AWS.
- Comando local que processa uma pasta no formato de `corpus/predios` e grava um relatório em Markdown, em português, numa pasta fora do git. A ficha do prédio faz o papel da pessoa que confirmou prédio, tipo e data.

## Regras

**Acesso**
- Quem pode ler sai de `contracts/access`, pelo tipo e pelo prédio. Não use a lista `perfis` da ficha.
- Sem prédio, sem tipo ou com tipo que nenhum perfil pode ler, o documento fica bloqueado e aparece no relatório. Nunca é aberto para todos.

**Repetição e versões**
- Mesmo conteúdo no mesmo prédio: nada muda.
- Mesmo conteúdo em outro prédio: outro documento, com o próprio acesso.
- Conteúdo novo para um documento existente: a versão nova substitui a anterior de uma vez.
- Falha em qualquer etapa: a versão anterior continua disponível, inteira. Se não havia anterior, nada aparece.

**Exclusão**
- O documento some das leituras na hora e entra na lista de exclusões.
- A lista é reaplicada depois de restaurar uma cópia antiga; o documento não volta.
- A remoção física apaga todas as versões, textos e trechos. Uma função remove o que foi excluído há 30 dias ou mais; a data atual vem de fora, para poder ser testada.
- Uma pessoa pode desfazer a exclusão antes da remoção física.

**Relatório**
- Documentos liberados, recusados e bloqueados, com o motivo; páginas ignoradas; tabelas com e sem dúvida; quantidade e tamanho dos trechos; quantos dados pessoais foram mascarados, sem mostrar nenhum.

**Registros técnicos**
- Só por `atrio_worker.logging`. Nada de texto, título ou nome de arquivo.

## Fora do escopo

Regras alteradas por atas (entrega 2), vetores, fila, Lambda, telas de envio e sugestão de tipo por IA.
