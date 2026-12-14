"""Search benchmark: seed N products, then for "no index" and "pg_trgm GIN index" record
EXPLAIN ANALYZE and a locust load test against the real app. Writes docs/benchmarks/.

    BENCH_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/ecommerce_bench \
    python scripts/bench_search.py --products 50000 --users 50 --duration 30
"""

import argparse
import csv
import os
import random
import socket
import string
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "benchmarks"
BENCH_URL = os.environ.get("BENCH_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/ecommerce_bench")
os.environ["DATABASE_URL"] = BENCH_URL  # before importing app.*
sys.path.insert(0, str(ROOT))

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

INDEX_NAME = "ix_products_name_trgm"
CREATE_INDEX = f"CREATE INDEX {INDEX_NAME} ON products USING gin (name gin_trgm_ops)"
# Same SQL shape the endpoint emits for GET /api/products/search?name=<term>
SEARCH_SQL = (
    "SELECT id, name, description, price, category, inventory FROM products "
    "WHERE name ILIKE :pattern ESCAPE '\\' ORDER BY id LIMIT 20 OFFSET 0"
)

ADJ = "vintage archival raw distressed oversized cropped washed pleated waxed quilted".split()
MATERIAL = "denim wool leather cotton linen nylon canvas suede cashmere silk".split()
NOUN = "jacket jeans hoodie blazer boots trousers shirt coat tee sneakers vest scarf".split()
CATEGORIES = "Jeans Hoodies Blazers Footwear Tops Trousers Outerwear Accessories".split()


def ensure_database(url: str) -> None:
    u = make_url(url)
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        if not c.execute(text("SELECT 1 FROM pg_database WHERE datname=:d"), {"d": u.database}).scalar():
            c.execute(text(f'CREATE DATABASE "{u.database}"'))
    admin.dispose()


def seed(engine, n: int, rng: random.Random) -> None:
    with engine.begin() as c:
        have = c.execute(text("SELECT count(*) FROM products")).scalar()
    if have >= n:
        print(f"products already seeded: {have}")
        return
    rows = []
    for _ in range(n - have):
        code = "".join(rng.choices(string.ascii_uppercase + string.digits, k=8))
        rows.append({
            "name": f"{rng.choice(ADJ).title()} {rng.choice(MATERIAL).title()} {rng.choice(NOUN).title()} {code}",
            "description": "seeded for benchmark",
            "price": round(rng.uniform(20, 2000), 2),
            "category": rng.choice(CATEGORIES),
            "inventory": rng.randint(0, 50),
        })
    with engine.begin() as c:
        c.execute(
            text("INSERT INTO products (name, description, price, category, inventory) "
                 "VALUES (:name, :description, :price, :category, :inventory)"),
            rows,
        )
    print(f"seeded {len(rows)} products")


def pick_terms(engine, rng: random.Random, k: int = 500) -> list[str]:
    """Lower-case 5-char fragments of product codes: selective substring searches (~1 match each)."""
    with engine.connect() as c:
        names = [r[0] for r in c.execute(text("SELECT name FROM products ORDER BY random() LIMIT :k"), {"k": k})]
    terms = []
    for name in names:
        code = name.rsplit(" ", 1)[-1]
        start = rng.randint(0, len(code) - 5)
        terms.append(code[start:start + 5].lower())
    return terms


def set_index(engine, on: bool) -> None:
    with engine.begin() as c:
        c.execute(text(f"DROP INDEX IF EXISTS {INDEX_NAME}"))
        if on:
            c.execute(text(CREATE_INDEX))
        c.execute(text("ANALYZE products"))


def explain(engine, term: str) -> str:
    params = {"pattern": f"%{term}%"}
    with engine.connect() as c:
        for _ in range(3):  # warm the cache so we compare plans, not disk
            c.execute(text(SEARCH_SQL), params).all()
        rows = c.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + SEARCH_SQL), params).all()
    return "\n".join(r[0] for r in rows)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server(port: int, workers: int) -> subprocess.Popen:
    import httpx

    env = {**os.environ, "DATABASE_URL": BENCH_URL, "SECRET_KEY": "bench", "ALGORITHM": "HS256",
           "STRIPE_SECRET_KEY": ""}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
         "--workers", str(workers), "--log-level", "warning"], cwd=ROOT, env=env)
    for _ in range(150):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1).status_code == 200:
                return proc
        except httpx.HTTPError:
            time.sleep(0.2)
    proc.kill()
    raise RuntimeError("server did not start")


def load_test(port: int, label: str, users: int, duration: int) -> dict:
    prefix = OUT / f"locust_{label}"
    env = {**os.environ, "SEARCH_TERMS_FILE": str(OUT / "search_terms.txt")}
    subprocess.run(
        [sys.executable, "-m", "locust", "-f", str(ROOT / "scripts" / "locustfile.py"), "--headless",
         "-u", str(users), "-r", str(users), "-t", f"{duration}s", "--host", f"http://127.0.0.1:{port}",
         "--csv", str(prefix), "--only-summary", "--loglevel", "WARNING"],
        cwd=ROOT, env=env, check=True)
    with open(f"{prefix}_stats.csv", newline="") as f:
        agg = next(r for r in csv.DictReader(f) if r["Name"] == "Aggregated")
    return {
        "requests": int(agg["Request Count"]),
        "failures": int(agg["Failure Count"]),
        "rps": float(agg["Requests/s"]),
        "p50": float(agg["50%"]),
        "p95": float(agg["95%"]),
        "p99": float(agg["99%"]),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--products", type=int, default=50_000)
    ap.add_argument("--users", type=int, default=50)
    ap.add_argument("--duration", type=int, default=30)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--workers", type=int, default=1, help="uvicorn worker processes")
    args = ap.parse_args()

    from app.db_init import init_db

    OUT.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    ensure_database(BENCH_URL)
    engine = create_engine(BENCH_URL)
    init_db(engine)
    seed(engine, args.products, rng)
    with engine.connect() as c:
        n_products = c.execute(text("SELECT count(*) FROM products")).scalar()
    terms = pick_terms(engine, rng)
    (OUT / "search_terms.txt").write_text("\n".join(terms) + "\n")

    results = {}
    for label, on in (("no_index", False), ("trgm_index", True)):
        set_index(engine, on)
        plan = explain(engine, terms[0])
        (OUT / f"explain_{label}.txt").write_text(f"-- term: {terms[0]!r}, products: {n_products}\n{plan}\n")
        print(f"\n== {label} ==\n{plan}")
        port = free_port()
        server = start_server(port, args.workers)
        try:
            results[label] = load_test(port, label, args.users, args.duration)
        finally:
            server.terminate()
            server.wait(timeout=10)
        print(results[label])

    lines = [
        f"Products: {n_products}. Load: {args.users} concurrent users, {args.duration}s each, closed loop, "
        f"random selective substring terms. {args.workers} uvicorn worker(s); "
        "locust, API and PostgreSQL on one machine.",
        "",
        "| Index | Requests/s | p50 (ms) | p95 (ms) | p99 (ms) | Requests | Failures |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for label, name in (("no_index", "none (seq scan)"), ("trgm_index", "pg_trgm GIN")):
        r = results[label]
        lines.append(f"| {name} | {r['rps']:.1f} | {r['p50']:.0f} | {r['p95']:.0f} | {r['p99']:.0f} | "
                     f"{r['requests']} | {r['failures']} |")
    (OUT / f"results_u{args.users}_w{args.workers}.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    engine.dispose()


if __name__ == "__main__":
    main()
