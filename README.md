# ecommerce_api

FastAPI + PostgreSQL + SQLAlchemy store backend (products, carts, orders, Stripe payments).
The point of this repo is to show that it stays correct under real conditions: concurrent checkouts,
retried and out-of-order Stripe webhooks, and search under load. Each claim below has a test or a measurement behind it.

## Run it

Needs Python 3.12+ and a running PostgreSQL (17 tested).

```bash
python -m venv venv && venv/bin/pip install -r requirements.txt        # Windows: venv\Scripts\
cp .env.example .env                                                    # then set DATABASE_URL, SECRET_KEY
python init_db.py                                                       # tables + pg_trgm extension
uvicorn app.main:app --reload                                           # http://localhost:8000/docs
```

`init_db.py` is safe to rerun. Stripe keys are optional and read from an
untracked `.env` (see `.env.example`). Without `STRIPE_SECRET_KEY`, checkout still creates the order but returns no
payment URL.

## Run the tests

Tests run against a real PostgreSQL, never SQLite: row locking and isolation behave differently, so a concurrency
test on SQLite proves nothing.

```bash
venv/bin/pip install -r requirements-dev.txt
export TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/ecommerce_test   # the default; created if missing
ruff check .
pytest -q
for i in $(seq 1 50); do pytest -q tests/test_concurrency.py || break; done   # flakiness check
```

CI (`.github/workflows/ci.yml`) runs lint, the full suite, and the concurrency test 20 times in a row, against a
PostgreSQL 17 service container, on every push.

## Architecture

```mermaid
flowchart LR
    client[Client / frontend] -->|JWT| api[FastAPI app]
    stripe[Stripe] -->|signed webhook| api
    api -->|Checkout Session| stripe
    subgraph api_inner[app/]
      routes[routes: products, cart, orders, admin, payment/webhook]
      sm[order_state.apply_transition<br/>the only writer of Order.status]
      routes --> sm
    end
    api --- api_inner
    api_inner -->|SQLAlchemy, one transaction per request| pg[(PostgreSQL 17<br/>products, carts, orders,<br/>order_items, processed_stripe_events)]
```

Checkout flow: `POST /api/orders/checkout` reserves stock and creates the order in one transaction and commits. Only
then does it call Stripe, so no row lock is held during network I/O. Stripe later sends `checkout.session.completed`
to `POST /api/payment/webhook`, which moves the order to `paid`.

## 1. No overselling under concurrent checkouts

**Bug:** two buyers check out the last unit at once, both read `stock = 1`, both succeed.

**Test** (`tests/test_concurrency.py`): a product with stock 5; 20 users each try to buy one, with all 20 requests
released together by a barrier against a live uvicorn server. Asserts exactly 5 `201`, 15 `409`, and stock ends at
0, never below.

**Before** (read the row, check `inventory >= qty` in Python, write `inventory - qty`): the test fails. Every request
reads the same stock value, so the decrements overwrite each other (lost update) and more orders succeed than units
exist. Full output: [`docs/evidence/concurrency_before.txt`](docs/evidence/concurrency_before.txt).

```
AssertionError: expected exactly 5 successes, got 20: [201, 201, ... x20]          # stock 5, 20 buyers
AssertionError: expected exactly 5 successes, got 12: [201, 201, ... x12]          # multi-product variant
```

**Fix** (`app/routes/orders.py`, `reserve_stock`): one atomic conditional update:

```sql
UPDATE products SET inventory = inventory - :qty WHERE id = :id AND inventory >= :qty
```

Zero rows updated means out of stock. PostgreSQL takes the row lock for the UPDATE and re-checks the `WHERE` against
the latest committed row, so the check and the write cannot interleave. Stock reservation, order creation and
emptying the cart run in one transaction: if any line is out of stock, everything rolls back. Lines are reserved in
`product_id` order, so two multi-item checkouts always lock rows in the same order and cannot deadlock. A
`CHECK (inventory >= 0)` constraint is the last line of defence.

**After:** both concurrency tests pass: exactly 5 orders, 15 `409`s, final stock exactly 0, no `500`s or
deadlocks. **50 out of 50** consecutive runs passed ([`docs/evidence/concurrency_after.txt`](docs/evidence/concurrency_after.txt)).

Related races found in review and covered by tests:
- One user firing several checkouts at once on the same cart: the cart row is locked `FOR UPDATE`, so exactly one
  order is created and the others get `400 Cart is empty`.
- A stale `Order` already loaded in the session (for the ownership check) could have hidden a concurrent `paid` from
  `apply_transition`. It uses `populate_existing()` so the row it locks is the row it checks. The regression test
  fails without that line.

**Admin restocks.** `PATCH /api/admin/update-price` takes a relative `inventory_delta` instead of an absolute
`inventory`, applied as one `UPDATE ... SET inventory = inventory + :delta WHERE inventory + :delta >= 0`. An
absolute set would overwrite checkouts that land between the admin reading the stock and writing it (a lost update).
`tests/test_admin_inventory.py` runs 20 checkouts and 10 restocks at once and checks that the final stock accounts
for every one; sending the old `inventory` field returns `422` rather than being silently ignored.

## 2. Idempotent Stripe webhooks

`app/routes/checkout.py`:

- **Signature first.** `stripe.Webhook.construct_event` with `STRIPE_WEBHOOK_SECRET` runs before anything else.
  A missing, tampered or wrongly signed payload gets `400`.
- **Dedup in the same transaction.** The event ID goes into `processed_stripe_events` (unique on `event_id`) in the
  same transaction as the order update. A replay hits the unique constraint and returns `200` with no change. If two
  copies arrive at the same moment, the second blocks on the unique index until the first commits, then fails.
- **Out-of-order events.** A `charge.refunded` arriving while the order is still `created` cannot be applied
  (`created -> refunded` is illegal). The handler rolls back without recording the event and returns `409`, so
  Stripe retries it after the payment event has landed. Stale events whose moment has passed (a session `expired`
  after it was `paid`) are recorded and ignored with `200`, so Stripe stops retrying.

- **Partial refunds** (`charge.refunded` with `refunded: false`) leave the order `paid`. Only a full refund moves it.
- **Money moved but the order can't follow** (paid after cancel, refunded after shipping): the event is recorded,
  and an error is logged as `NEEDS MANUAL ACTION`. Cancelling an order also expires its Stripe Checkout session, so
  it can no longer be paid.
- Only a violation of the event-ID constraint counts as a duplicate. Any other integrity error returns `500`, so
  Stripe retries instead of the event being dropped.

Tests (`tests/test_webhooks.py`): the same signed event sent twice, and also from 10 threads at once, changes the order once and stores one event row; a
tampered body, a missing signature and a wrong secret are rejected; a refund before payment gets `409`, then succeeds
after the payment; session expiry cancels and restocks.

## 3. Order state machine

`app/order_state.py` defines the states, the transition table and `apply_transition()`, the only code that changes
`Order.status`. The checkout cancel path, the user cancel endpoint, the admin ship/deliver endpoints and every webhook
handler go through it. It locks the order row (`SELECT ... FOR UPDATE`) so concurrent transitions on one order
serialise, raises `IllegalTransition` on anything not in the table, and restocks on entry to `cancelled` or
`refunded`.

```mermaid
stateDiagram-v2
    [*] --> created: checkout (stock reserved)
    created --> paid: pay (checkout.session.completed)
    created --> cancelled: cancel (user, or checkout.session.expired) / restock
    paid --> shipped: ship (admin)
    paid --> refunded: refund (charge.refunded) / restock
    shipped --> delivered: deliver (admin)
    delivered --> [*]
    cancelled --> [*]
    refunded --> [*]
```

`tests/test_order_state.py` is table-driven over all 30 `(state, event)` pairs, with the expected outcome of each
written out by hand rather than derived from the table under test. It also checks the API paths: illegal transitions
get `409`, non-admins get `403`, and another user's order is a `404`.

## 4. Search: trigram index and load test

`GET /api/products/search?name=...` does a case-insensitive substring match (`ILIKE '%term%'`, with user wildcards
escaped), ordered and paginated. `ix_products_name_trgm` is a `pg_trgm` GIN index on `products.name`.

Measured with `scripts/bench_search.py`, which seeds the products, runs `EXPLAIN ANALYZE` and a locust load test with
the index dropped and then created, and writes everything to [`docs/benchmarks/`](docs/benchmarks/).

Query alone (`EXPLAIN ANALYZE`, 50,000 products, selective term, warm cache):

| Index | Plan | Execution time |
|---|---|---:|
| none | Seq Scan, 49,999 rows removed by filter | 18.6 ms |
| pg_trgm GIN | Bitmap Index Scan on `ix_products_name_trgm` | 0.031 ms |

Load test, locust: 50 concurrent users, 30 s, closed loop, random selective substring terms. API (4 uvicorn
workers), PostgreSQL 17 and locust all ran on one 16-core Windows machine.

| Index | Requests/s | p50 | p95 | p99 | Failures |
|---|---:|---:|---:|---:|---:|
| none | 359.7 | 84 ms | 370 ms | 980 ms | 0 / 10,583 |
| pg_trgm GIN | 850.0 | 43 ms | 81 ms | 160 ms | 0 / 25,018 |

With a single uvicorn worker, both runs land at about 330 req/s with the same p50
([`results_u50_w1.md`](docs/benchmarks/results_u50_w1.md)). There the Python process is the bottleneck, not the
database, so the index only shows end to end once the app tier can push more queries than a sequential scan can serve.

Reproduce: `python scripts/bench_search.py --products 50000 --users 50 --duration 30 --workers 4` (set
`BENCH_DATABASE_URL`).

Limits: trigram search needs terms of 3 or more characters to use the index. With `ORDER BY id LIMIT n`, a very
common term may get a primary-key walk instead, which is fine because matches are found early. The benchmark uses
selective terms, the case where a sequential scan hurts.

## Known gaps

- Without `STRIPE_SECRET_KEY`, checkout orders stay `created`, holding stock, until the user cancels. Nothing expires
  them. A production version needs a sweeper for stale `created` orders.
- Schema is created with `create_all`, so there are no migrations. An existing database needs the new tables, the
  `ck_products_inventory_non_negative` constraint and the trigram index added by hand (or recreate it).
- The CI workflow was written but has not run yet. Tests ran against a local PostgreSQL 17.

## API summary

| Method | Path | Who |
|---|---|---|
| POST | `/api/register`, `/api/login` | anyone |
| GET | `/api/products/`, `/api/products/{id}`, `/api/products/search` | anyone |
| POST/DELETE/GET | `/api/cart/add`, `/api/cart/remove`, `/api/cart/view` | user |
| POST | `/api/orders/checkout` | user |
| GET / POST | `/api/orders/{id}`, `/api/orders/{id}/cancel` | owner |
| POST | `/api/admin/orders/{id}/ship`, `/api/admin/orders/{id}/deliver` | admin |
| POST/PATCH/DELETE | `/api/admin/add-product`, `/api/admin/update-price`, `/api/admin/remove-product` | admin |
| POST | `/api/payment/webhook` | Stripe (signed) |
