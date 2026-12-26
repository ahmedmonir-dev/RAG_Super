# Case study: from 20% to 85%

## The problem

The original project was a normal RAG pipeline. Each sales row became a sentence, the sentences went
into a vector database, and a small model answered from the 15 to 25 most similar ones.

It looked fine until the answers were checked:

| Question | It said | Correct |
|---|---|---|
| How many orders in 2017? | 10 | 1,687 |
| Which state is least profitable? | Maine | Texas, which lost $25,729 |
| How many products were returned in 2016? | an estimate | the data has nothing on returns |

## Why RAG was the wrong tool

"How many" and "which is highest" need **every** row. Search returns the **most similar** rows. No
better embedding, prompt or model fixes that, because the missing rows never reach the model.

## Measure first

Before changing anything, 132 questions were written, with the correct answers stored as SQL. 54 were
locked away for the end. The original scored 20% on those.

The scorer needed checking too. An early version read "2017 ($733,215)" as a negative number, which
made the old system look worse than it was.

## What replaced it

**The model chooses and explains. Code computes.** The model fills in a small form: metric, split,
filters. Code checks the form, builds the SQL and runs it. Retrieval is now used only for what it is
good at, written documents.

Then the answer is checked: a number that no tool returned sends it back once. If the second try
fails too, the user gets the table without prose.

One case shows why. Asked how much more was sold in November than in October, the model added up the
months itself and got $153,138. The truth is $152,138. It looks right, and only the check caught it.

## Result

Run once on the finished agent: **46 of 54 held-out questions fully correct, 85%** (73% to 92%), against
11 of 54 for the original (12% to 33%). Of the 8 misses, 4 were wrong answers, 3 times it gave up and
once it asked back when the question was clear.

It did better on the development questions, 94%. That gap is why held-out questions exist: 94% is
what I tuned on, and 85% is the figure to quote. The goal was 90%, so it was missed.

Document questions reached 55% (6 of 11). Search is not the main cause: it had the right section in its
first five for 95% of the held-out search questions. The model then has to use it, and cite it, correctly.

## What went wrong on the way

1. **The first agent refused everything.** The model chose the right tool, metric and year, but sent
   a list as text and `==` instead of `=`. Code now repairs the format and never the meaning.
2. **A true number answered the wrong question.** Asked for Furniture's 2017 margin, it gave the
   four-year margin, 2.49%. The real one is 1.40%. An answer that ignores a year in the question is now
   sent back.
3. **Growth ran backwards.** The model compared 2014 with 2017 instead of 2017 with 2014, so 51%
   growth came out as a 34% fall. Code now always measures the later period against the earlier.
4. **Hybrid search lost.** The plan was keywords plus embeddings plus a reranker. On the development
   questions embeddings alone did better, so the extra parts were left out.

The pattern: each fix moved a decision from the model into code.

## What the numbers do not say

- **The model changed too.** With the original `llama3.2:3b`, the new agent scored 21% on the
  development questions, against 27% for the original. The gain needs both the design and a model
  that calls tools reliably. The original was not run with the new model, so the two effects are not
  separated.
- **The sets are small.** Use the intervals, not only the percentages.
- **The authors wrote the questions.** Real users will ask things nobody thought of.
- **It is still slow.** The median is 43 seconds on this laptop, against 62 for the original, measured on only
  11 questions.

## Still wrong

- Unclear questions are often answered with an assumption instead of a question back.
- Questions that combine a written rule with a calculation fail most often.
- "More than 20%" is sometimes turned into "20% or more", which here changes the answer a lot. The SQL is
  shown, so a careful reader can see it, but nothing stops it.

## Next

Run the original pipeline with the new model to separate the two effects, try a faster model through
the same interface, and collect questions from people who did not build it.
