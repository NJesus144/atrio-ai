# 10. Regras atuais

## Objetivo

Garantir que o material entregue à IA traga a regra que vale hoje, e nunca a antiga como atual.

## Escopo

- Uma lista de mudanças separada dos documentos. No comando local, as fichas a preenchem: `alteracoes` e `validade_em_duvida`. Só entra mudança com quem a confirmou.
- Uma etapa entre a busca (tarefa 09) e a resposta (tarefa 11), que recebe os trechos encontrados, a pessoa e a data, e devolve o material.

## Regras

**Mudança em vigor na data**
- O texto antigo marcado sai do material. No lugar dele fica a informação de que foi alterado. O resto do trecho continua valendo.
- `substitui`: a regra atual acompanha o material, com documento e página, mesmo que a busca não a tenha encontrado. Ela não conta nos 5 trechos.
- `revoga`: o trecho que revogou acompanha o material.
- `suspende`: o trecho que suspendeu acompanha, com início e fim. Depois do fim, a regra original volta sem aviso, e a suspensão não aparece como atual.
- `inclui`: não há texto antigo; a regra nova é encontrada pela busca.
- Mudança que ainda não começou: a regra de hoje continua, e o material informa a partir de quando muda, se a pessoa puder ler o documento que mudou.
- Mudanças em sequência: vale a última. Uma regra substituída por outra que também foi substituída **não** volta ao texto original quando o prazo da primeira acaba. Só a suspensão volta.

**Mudança que a pessoa não pode ler**
- O texto antigo sai do material do mesmo jeito. No lugar dele fica só a informação de que a regra não pode ser confirmada. Nada indica que existe outro documento, de que tipo é ou o que diz.

**Validade em dúvida**
- O texto continua no material, sempre com a marca de dúvida. O documento de origem acompanha só se a pessoa puder lê-lo.
- O sistema não diz que a regra é inválida e não cita limite legal.

**Ligação perdida**
- Cada texto marcado precisa ser encontrado no documento. Se não for, por exemplo depois de uma versão nova, o documento sai da busca até uma pessoa conferir, e isso aparece no relatório.

**Ficha que não dá para aplicar com segurança**
- É recusada com erro claro, em vez de interpretada: mudanças que competem pela mesma regra sem ligação entre si, e ligação com uma mudança que não existe ou não foi confirmada.
- Texto marcado que está no título de uma seção ou do documento conta como ligação perdida: o documento sai da busca e aparece no relatório.

**Acesso**
- Todo trecho acrescentado passa pela mesma conferência de acesso da busca.

## Fora do escopo

Perguntas sobre regras antigas, sugestão de mudanças por IA, tela para confirmar mudanças e detecção automática de contradições.
