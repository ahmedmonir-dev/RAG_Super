# Evaluation: agent:qwen3.5:4b

Written by `python -m evaluation.run`. Do not edit.

- Questions answered: 157 of 157
- Answers collected: 2026-12-26
- Machine: Windows, Intel64 Family 6 Model 140 Stepping 1, GenuineIntel

## Held-out set

| | Questions | Correct | Partial | Wrong | Correct, 95% interval |
|---|---|---|---|---|---|
| total | 9 | 8 | 0 | 1 | 89% (56% to 98%) |
| ranking | 9 | 9 | 0 | 0 | 100% (70% to 100%) |
| comparison | 6 | 5 | 0 | 1 | 83% (44% to 97%) |
| trend | 6 | 5 | 0 | 1 | 83% (44% to 97%) |
| margin | 6 | 4 | 0 | 2 | 67% (30% to 90%) |
| multi_filter | 6 | 6 | 0 | 0 | 100% (61% to 100%) |
| follow_up | 4 | 4 | 0 | 0 | 100% (51% to 100%) |
| ambiguous | 3 | 2 | 0 | 1 | 67% (21% to 94%) |
| unanswerable | 5 | 3 | 0 | 2 | 60% (23% to 88%) |
| **All** | 54 | 46 | 0 | 8 | 85% (73% to 92%) |

## Development set

| | Questions | Correct | Partial | Wrong | Correct, 95% interval |
|---|---|---|---|---|---|
| total | 13 | 13 | 0 | 0 | 100% (77% to 100%) |
| ranking | 13 | 13 | 0 | 0 | 100% (77% to 100%) |
| comparison | 10 | 9 | 0 | 1 | 90% (60% to 98%) |
| trend | 8 | 8 | 0 | 0 | 100% (68% to 100%) |
| margin | 8 | 7 | 0 | 1 | 88% (53% to 98%) |
| multi_filter | 8 | 8 | 0 | 0 | 100% (68% to 100%) |
| follow_up | 6 | 6 | 0 | 0 | 100% (61% to 100%) |
| ambiguous | 5 | 2 | 0 | 3 | 40% (12% to 77%) |
| unanswerable | 7 | 7 | 0 | 0 | 100% (65% to 100%) |
| **All** | 78 | 73 | 0 | 5 | 94% (86% to 97%) |

## Document questions, held-out set

| | Questions | Correct | Partial | Wrong | Correct, 95% interval |
|---|---|---|---|---|---|
| document | 8 | 5 | 1 | 2 | 62% (31% to 86%) |
| mixed | 3 | 1 | 1 | 1 | 33% (6% to 79%) |
| **All** | 11 | 6 | 2 | 3 | 55% (28% to 79%) |

## Document questions, development set

| | Questions | Correct | Partial | Wrong | Correct, 95% interval |
|---|---|---|---|---|---|
| document | 10 | 8 | 1 | 1 | 80% (49% to 94%) |
| mixed | 4 | 2 | 1 | 1 | 50% (15% to 85%) |
| **All** | 14 | 10 | 2 | 2 | 71% (45% to 88%) |

## Cost per answer

- Latency: p50 37.1 s, p95 81.5 s
- Prompt tokens, mean: 6,358
- Output tokens, mean: 131
- Price, mean: $0.00000, $0.00 in total
