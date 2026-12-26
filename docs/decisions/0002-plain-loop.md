# 2. A plain loop, no agent framework

**Decision.** The agent is a `for` loop of at most six model calls in `agent.py`.

**Why.** The parts that make the answers trustworthy are the number check, the argument repair and
the rules for giving up. A framework offers none of them, and would hide the loop they hook into.

**When to change it.** Several agents that hand work to each other, or runs that must survive a
restart.
