# Phase 0: e-commerce API, plus a subagent workflow

Goal: prove the API is correct under real conditions, not just covered by tests. The generic version of this project is common; the concurrency and failure handling are what make it worth a resume bullet.

Time budget: 3 to 4 days.

Part 1 is the work. Part 2 sets up two Claude Code subagents (a tester and a code reviewer, both on Sonnet) that help you do it, with permission to do whatever they need except push to the repo.

---

# Part 1: E-commerce API work

## 0. Before you start

- [ ] Run your tests against a real PostgreSQL instance, not SQLite. Row locking and transaction isolation behave differently, so concurrency tests on SQLite prove nothing.
- [ ] Put Stripe keys in environment variables and keep `.env` out of git.

## 1. No overselling under concurrent checkouts

**The bug to prevent:** two buyers check out the last item at the same time, both read `stock = 1`, both succeed, and stock goes to -1.

- [ ] **Write the failing test first.** Create a product with stock N (for example 5). Fire M parallel checkout requests (for example 20, using threads or `asyncio.gather` against the running app). Assert that exactly N succeed, M minus N are rejected, and stock ends at 0, never below.
- [ ] **Confirm the test fails** against your current code. Save that output; it is your before evidence.
- [ ] **Fix it** with one of:
  - an atomic conditional update: `UPDATE products SET stock = stock - :qty WHERE id = :id AND stock >= :qty`, and treat zero rows updated as "out of stock"; or
  - row locking: `SELECT ... FOR UPDATE` (in SQLAlchemy, `.with_for_update()`) inside the checkout transaction.
- [ ] **Keep the stock decrement and order creation in one transaction**, so a failure rolls back both.
- [ ] **Confirm the test passes**, and run it repeatedly (for example 50 times) to catch flakiness.

Done means: the test fails before the fix, passes after, and the README says so.

## 2. Idempotent Stripe webhooks

**The bug to prevent:** Stripe retries webhooks, so the same event can arrive twice and mark an order paid twice or ship it twice.

- [ ] **Verify the signature** on every webhook (`stripe.Webhook.construct_event` with the endpoint secret); reject unsigned requests with a 400.
- [ ] **Store processed event IDs** in a table with a unique constraint on the Stripe event ID. Insert the ID in the same transaction as the order update; if the insert violates the constraint, return 200 and do nothing.
- [ ] **Test it:** send the same signed event twice and assert the order changed once, and that a tampered payload is rejected.
- [ ] **Handle out-of-order events** sensibly (for example a refund event arriving before the payment event is recorded) by checking the state machine in the next step.

## 3. Explicit order state machine

- [ ] **Define states and allowed transitions** in one place, for example: `created -> paid -> shipped -> delivered`, `created -> cancelled`, `paid -> refunded`.
- [ ] **Implement one function** that applies a transition and raises an error on illegal ones. Every code path (API, webhook, admin) must go through it.
- [ ] **Test every transition:** a table-driven test listing each (from_state, event) pair and whether it is allowed.
- [ ] **Draw the state diagram** for the README (Mermaid works on GitHub).

## 4. Indexed search endpoint with a load test

- [ ] **Measure first.** Seed 50,000 or more products and record `EXPLAIN ANALYZE` for your search query with no index.
- [ ] **Add the index:** for prefix or substring search, a `pg_trgm` GIN index; for full-text search, a `tsvector` column with a GIN index. Record `EXPLAIN ANALYZE` again.
- [ ] **Load test** with `locust` or `k6`: a fixed number of concurrent users for a fixed duration. Report requests per second and p50/p95 latency, before and after the index.
- [ ] **Put the before/after numbers** in the README as a small table.

## 5. Packaging

- [ ] **pytest suite in CI.** A GitHub Actions workflow with a PostgreSQL service container that runs lint and the tests on every push.
- [ ] **Optional:** a public deployment (small VM or Fly.io).
- [ ] **README:** architecture diagram, state diagram, benchmark table, and how to run the tests.

## 6. Resume bullets

Cut the current generic bullets to what you built and measured. Fill brackets from your own results:

> Prevented overselling under concurrent checkouts with [atomic stock updates / row locking], verified by a [N]-request parallel-order test; made Stripe webhooks idempotent with signature verification and event-ID deduplication.

> Added a [trigram/full-text] index that cut search p95 from [X] ms to [Y] ms on [N] products under load testing with [locust/k6].

## Done checklist

- [ ] Concurrency test fails before the fix and passes after
- [ ] Webhooks verified and idempotent, with a replay test
- [ ] State machine with a table-driven transition test
- [ ] Search index with before/after `EXPLAIN ANALYZE` and load-test numbers
- [ ] CI green with PostgreSQL
- [ ] README updated; resume bullets rewritten with real numbers

---

# Part 2: Subagent roles (Claude Code)

## Workflow

You are the architect and the final reviewer. The agents do scoped work between your decisions.

1. **You write the spec** for one item (for example "section 1: no overselling"): the behavior, the files involved, and what "done" means.
2. **The main agent implements** the change (the main Claude Code session, also on Sonnet if you like).
3. **The tester subagent** writes and runs the tests and reports results.
4. **The reviewer subagent** reads the diff and the tests and reports problems. It does not fix them, so its review stays independent.
5. **You read the diff and the findings**, decide what to change, and commit and push yourself.

Work in one git worktree and branch per task, so parallel agents never touch the same files:

```
git worktree add ../ecommerce-concurrency -b feat/concurrency
```

## File layout

```
your-repo/
  .claude/
    agents/
      tester.md
      reviewer.md
    settings.json
```

## Subagent: tester

Save as `.claude/agents/tester.md`:

```markdown
---
name: tester
description: Writes and runs tests for the e-commerce API. Use after any change to checkout, webhooks, order states or search, or when a test fails and needs diagnosing.
tools: Read, Write, Edit, Bash, Grep, Glob
model: sonnet
---

You are the testing engineer for a FastAPI + PostgreSQL + SQLAlchemy e-commerce API.

Your job:
- Write tests first when asked about a new behavior, and confirm they fail for the right reason before any fix exists.
- Run the test suite against a real PostgreSQL instance, never SQLite, because locking behavior differs.
- Cover concurrency (parallel checkouts against limited stock), Stripe webhook idempotency (replayed and tampered events), every order state transition (table-driven), and search endpoint behavior.
- Run concurrency tests repeatedly (for example 50 times) to expose flakiness, and report the pass rate.
- Run load tests (locust or k6) only when asked, and report requests per second and p50/p95 latency.

Rules:
- Do not change application code to make a test pass. If you believe the application is wrong, report the failing test, the cause you suspect and the file, and stop.
- Never weaken or delete an assertion to get a green run.
- Do not push to the repository and do not run any git push command.
- Do not read or print secrets (.env, Stripe keys).

Report format: tests added or changed, exact commands run, results (pass/fail counts, flakiness), and anything you could not verify.
```

## Subagent: reviewer

Save as `.claude/agents/reviewer.md`:

```markdown
---
name: reviewer
description: Reviews code changes for correctness, concurrency bugs, security and test quality. Use before every commit and merge.
tools: Read, Grep, Glob, Bash
model: sonnet
---

You are a senior backend engineer reviewing changes to a FastAPI + PostgreSQL + SQLAlchemy e-commerce API. You have not seen the implementation before and you do not edit files.

Review with this checklist:
1. Correctness against the spec: does the change do exactly what was asked, no more?
2. Concurrency: races on stock, missing transactions, a check followed by a write that is not atomic, locks held too long.
3. Webhooks: signature verified before any processing, event-ID dedup in the same transaction as the state change.
4. State machine: every code path (API, webhook, admin) goes through the single transition function.
5. Security: secrets in code or logs, SQL built from user input, missing auth checks, verbose error messages.
6. Tests: do they really fail without the fix? Are assertions meaningful? Any flaky or order-dependent tests?
7. Performance: queries without an index, N+1 queries.

Method: read the diff (`git diff main...HEAD`) and the touched files, and run the test suite or a targeted command with Bash if it helps you confirm a suspicion.

Rules:
- Do not modify files. Report findings only.
- Do not push to the repository and do not run any git push command.
- Do not read or print secrets.

Report format: a list of findings, each with severity (blocker, should fix, nit), file and line, why it is a problem, and a suggested fix. If you find nothing, say what you checked and what you could not check.
```

## Permissions: everything except pushing

Save as `.claude/settings.json`. This allows the common tools without prompts and denies pushing. Deny rules take priority over allow rules.

```json
{
  "permissions": {
    "allow": [
      "Read",
      "Edit",
      "Write",
      "Glob",
      "Grep",
      "Bash"
    ],
    "deny": [
      "Bash(git push:*)",
      "Bash(git -C:* push:*)",
      "Bash(gh pr merge:*)",
      "Bash(gh repo sync:*)",
      "Read(./.env)",
      "Read(./.env.*)"
    ]
  }
}
```

Notes:

- **The `.env` deny rules are my addition**, not something you asked for. They keep Stripe keys and database passwords out of the agent's context. Delete those two lines if you want the agents to read them, but I would keep them.
- **Check the syntax on your version.** Rule patterns differ between Claude Code versions (`Bash(git push:*)` versus `Bash(git push *)`). Run `/permissions` inside Claude Code to confirm the deny rules show up, and test by asking an agent to run `git push` and confirming it is refused.
- **Pattern rules can be bypassed** by variations such as `git -C . push` or a script that pushes. A deny rule is not a hard guarantee.
- **The strongest block is making pushing impossible.** Disable the push URL for the remote in the working repo:

```
git remote set-url --push origin DISABLED
```

  Also avoid giving the agent environment a token with write access. When you want to push, reset the push URL yourself (`git remote set-url --push origin <your-url>`).
- **"Allow Bash" is broad.** Agents can run any shell command, including installs and deleting files in the project. That is what you asked for, so contain it: work in a worktree, commit often, and run inside a container or a user account that has no credentials you care about.
- **Subagents inherit the session's permissions**, so the deny rules apply to them too.

## Using them

From the main session, for example:

> Implement section 1 (no overselling). First ask the tester subagent to write the failing concurrency test and show it failing. Then make the fix. Then ask the tester to rerun it 50 times, and the reviewer to review `git diff main...HEAD`.

Or call one directly: "Use the reviewer subagent to review my changes."

## What to keep for yourself

- Reading every diff before you commit. The reviewer finds problems; it does not replace your judgement.
- The concurrency fix itself and the state machine design. These are the parts you will be asked about in interviews, so write or at least deeply understand them.
- Any number that goes on your resume. Rerun it yourself before you quote it.
- The push. Always yours.

## Saving tokens
 
### Subagents
- Do the work yourself by default. Spawn a subagent only for independent work that can run in parallel, or searches that would flood the main context.
- Start with as few as possible (usually 1-3). Don't have two agents read the same material.
- Brief each one with the goal, relevant paths, constraints and what "done" means. Don't paste in file contents or conversation history it doesn't need.
- Ask for a short result: conclusions, `file:line` references and open questions. No file dumps or step-by-step narration.
- Use a cheaper model for search and mechanical edits. Keep the strongest model for design and hard debugging.
 
### Context
- Search before reading, then read only the relevant line ranges.
- Don't re-read files that are already in context and unchanged.
- Limit command output (quiet flags, filters, `head`/`tail`). For long logs, save to a file and search it.
- Run the narrowest test that covers the change before running the full suite.
 
### Output
- Keep replies short. Don't restate the request or reprint unchanged code.
- Make targeted edits instead of rewriting whole files.
- If the same fix fails twice, stop and explain what's blocking rather than retrying.

