# 1. A typed metrics tool first, free SQL second

**Decision.** The model fills in a typed request (`query_metrics`). Code turns it into SQL.
`run_sql` exists for what the typed request cannot express.

**Why.** With free SQL, the model decides what "margin" means every time, and a wrong definition
still returns a number. With the typed request, margin is defined once, in `metrics.yaml`, and an
unknown name returns "Did you mean West?" instead of an empty result.

**Cost.** Each new kind of question may need a new option in the request. Free SQL covers the gap.

**Safety of `run_sql`.** Two layers, each tested alone: a parser that allows one SELECT over listed
tables and functions, and a read-only connection without file or network access. DuckDB says its
settings are not a sandbox, so `compose.yaml` also runs the app without write access or privileges.
