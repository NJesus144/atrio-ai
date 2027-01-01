# Tempos da release/1a-documents

Medidos pelo script, em minutos. "Implementação" vai da entrega da tarefa ao agente até o `verify`, com as correções. "Outros" é o intervalo entre passos.

| Tarefa | Total | Implementação | Verificação | Revisão | Outros | Rápidas | Completas | Reprovações | Falhas | Cortes |
|---|---|---|---|---|---|---|---|---|---|---|
| 01-read-pdfs | 3 | 0 | 1 | 2 | 0 | 1 | 0 | 0 | 0 | 0 |
| 02-read-borderless-tables | 49 | 33 | 3 | 13 | 0 | 2 | 0 | 1 | 0 | 0 |
| 03-mask-personal-data | 488 | 481 | 1 | 6 | 0 | 1 | 0 | 0 | 0 | 0 |
| 04-split-into-chunks | 20 | 11 | 3 | 7 | 0 | 2 | 0 | 1 | 0 | 0 |
| 05-publish-and-delete | 43 | 33 | 3 | 7 | 0 | 2 | 0 | 1 | 0 | 0 |
| 06-allow-resubmission | 15 | 6 | 2 | 6 | 0 | 1 | 0 | 0 | 0 | 0 |
| 07-flag-split-words | 152 | 129 | 11 | 12 | 0 | 4 | 0 | 2 | 0 | 0 |
| 08-mask-mobile-without-area-code | 33 | 19 | 5 | 9 | 0 | 2 | 0 | 1 | 0 | 0 |
| **Total** | 803 | 711 | 30 | 62 | 0 | | | | | |

## Passos mais demorados
- 08-mask-mobile-without-area-code, verificação rápida: worker, 128s
- 07-flag-split-words, verificação rápida: worker, 125s
- 08-mask-mobile-without-area-code, verificação rápida: worker, 125s
- 07-flag-split-words, verificação rápida: worker, 123s
- 07-flag-split-words, verificação rápida: worker, 107s

## Testes instáveis (falharam e passaram com o mesmo código)
Nenhum.
