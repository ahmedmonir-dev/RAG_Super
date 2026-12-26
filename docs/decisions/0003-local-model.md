# 3. `qwen3.5:4b` on the local machine

**Decision.** Only free local models. Of three, `qwen3.5:4b` is the default.

**Evidence.** Agent version 1 on the 78 development questions (`evaluation/reports/v1/`):

| Model | Correct | 95% interval | Median time |
|---|---|---|---|
| qwen3.5:4b | 88% | 80% to 94% | 42.5 s |
| lfm3:1.7b | 65% | 54% to 75% | 18.5 s |
| llama3.2:3b | 21% | 13% to 31% | 42.8 s |

`llama3.2:3b` is the model of the original pipeline, which scored 27% on the same questions. So the
new design alone did not help: it needs a model that calls tools reliably.

**Cost.** Answers take most of a minute on a laptop without a graphics card. `llm.py` hides the
provider, so a faster model is a one-line change.
