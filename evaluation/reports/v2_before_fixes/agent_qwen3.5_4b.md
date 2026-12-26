# Evaluation: agent:qwen3.5:4b

Written by `python -m evaluation.run`. Do not edit.

- Questions answered: 92 of 92
- Answers collected: 2026-12-26
- Machine: Windows, Intel64 Family 6 Model 140 Stepping 1, GenuineIntel

## Development set

| | Questions | Correct | Partial | Wrong | Correct, 95% interval |
|---|---|---|---|---|---|
| total | 13 | 13 | 0 | 0 | 100% (77% to 100%) |
| ranking | 13 | 13 | 0 | 0 | 100% (77% to 100%) |
| comparison | 10 | 9 | 0 | 1 | 90% (60% to 98%) |
| trend | 8 | 6 | 0 | 2 | 75% (41% to 93%) |
| margin | 8 | 6 | 0 | 2 | 75% (41% to 93%) |
| multi_filter | 8 | 8 | 0 | 0 | 100% (68% to 100%) |
| follow_up | 6 | 6 | 0 | 0 | 100% (61% to 100%) |
| ambiguous | 5 | 2 | 0 | 3 | 40% (12% to 77%) |
| unanswerable | 7 | 7 | 0 | 0 | 100% (65% to 100%) |
| **All** | 78 | 70 | 0 | 8 | 90% (81% to 95%) |

## Document questions, development set

| | Questions | Correct | Partial | Wrong | Correct, 95% interval |
|---|---|---|---|---|---|
| document | 10 | 7 | 1 | 2 | 70% (40% to 89%) |
| mixed | 4 | 2 | 1 | 1 | 50% (15% to 85%) |
| **All** | 14 | 9 | 2 | 3 | 64% (39% to 84%) |

## Cost per answer

- Latency: p50 40.3 s, p95 76.7 s
- Prompt tokens, mean: 6,008
- Output tokens, mean: 130
- Price, mean: $0.00000, $0.00 in total
