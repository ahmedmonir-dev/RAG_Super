# Document search

Written by `python -m evaluation.retrieval`. Do not edit.

72 sections from 23 synthetic documents. Recall@5: the right section is among the first five. MRR: 1 divided by its position, averaged.

## Development set, 22 questions

| Search | Right one first | Recall@5, 95% interval | MRR |
|---|---|---|---|
| keyword | 59% | 77% (57% to 90%) | 0.68 |
| vector | 100% | 100% (85% to 100%) | 1.00 |
| hybrid | 77% | 95% (78% to 99%) | 0.86 |

## Held-out set, 22 questions

| Search | Right one first | Recall@5, 95% interval | MRR |
|---|---|---|---|
| keyword | 73% | 91% (72% to 97%) | 0.79 |
| vector | 77% | 95% (78% to 99%) | 0.86 |
| hybrid | 77% | 91% (72% to 97%) | 0.84 |
