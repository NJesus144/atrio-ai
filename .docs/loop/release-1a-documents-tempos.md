# Tempos da release/1a-documents

Medidos pelo script, em minutos. "Implementação" vai da entrega da tarefa ao agente até o `verify`, com as correções. "Outros" é o intervalo entre passos.

| Tarefa | Total | Implementação | Verificação | Revisão | Outros | Rápidas | Completas | Reprovações | Falhas | Cortes |
|---|---|---|---|---|---|---|---|---|---|---|
| 01-read-pdfs | 3 | 0 | 1 | 2 | 0 | 1 | 0 | 0 | 0 | 0 |
| 02-read-borderless-tables | 49 | 33 | 3 | 13 | 0 | 2 | 0 | 1 | 0 | 0 |
| 03-mask-personal-data | 488 | 481 | 1 | 6 | 0 | 1 | 0 | 0 | 0 | 0 |
| 04-split-into-chunks | 20 | 11 | 3 | 7 | 0 | 2 | 0 | 1 | 0 | 0 |
| 05-publish-and-delete | 43 | 33 | 3 | 7 | 0 | 2 | 0 | 1 | 0 | 0 |
| **Total** | 603 | 557 | 12 | 35 | 0 | | | | | |

## Passos mais demorados
- 05-publish-and-delete, verificação rápida: worker, 77s
- 05-publish-and-delete, verificação rápida: worker, 68s
- 02-read-borderless-tables, verificação rápida: worker, 58s
- 04-split-into-chunks, verificação rápida: worker, 55s
- 04-split-into-chunks, verificação rápida: worker, 54s

## Testes instáveis (falharam e passaram com o mesmo código)
Nenhum.
