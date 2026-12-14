"""Test harness. Runs against a real PostgreSQL database, never SQLite.

TEST_DATABASE_URL selects the database (default matches docker-compose.yml);
it is created if missing and its tables are rebuilt once per session.
"""

import hashlib
import hmac
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parent.parent

TEST_DATABASE_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/ecommerce_test"
)
WEBHOOK_SECRET = "whsec_test_secret"

# Must be set before `app` is imported. load_dotenv() never overrides these,
# so real keys in .env are never used by the tests.
TEST_ENV = {
    "DATABASE_URL": TEST_DATABASE_URL,
    "SECRET_KEY": "test-secret-key",
    "ALGORITHM": "HS256",
    "STRIPE_SECRET_KEY": "",
    "STRIPE_WEBHOOK_SECRET": WEBHOOK_SECRET,
}
os.environ.update(TEST_ENV)

assert make_url(TEST_DATABASE_URL).get_backend_name() == "postgresql", "tests require PostgreSQL"


def _ensure_database(url: str) -> None:
    u = make_url(url)
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :d"), {"d": u.database}).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{u.database}"'))
    admin.dispose()


_ensure_database(TEST_DATABASE_URL)

from app.auth_utils import create_access_token  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.db_init import init_db  # noqa: E402
from app.models import Cart, CartItem, Product, User  # noqa: E402

TABLES = "order_items, orders, processed_stripe_events, cart_items, carts, products, users"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    Base.metadata.drop_all(bind=engine)
    init_db(engine)
    yield
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_tables():
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.close()


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def live_server():
    """The real app under uvicorn in a separate process, for concurrent HTTP tests. Yields the base URL."""
    import httpx

    port = _free_port()
    env = {**os.environ, **TEST_ENV}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning"],
        cwd=ROOT,
        env=env,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 30
    while True:
        try:
            if httpx.get(f"{base}/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if time.time() > deadline or proc.poll() is not None:
            proc.kill()
            raise RuntimeError("live server did not start")
        time.sleep(0.2)
    yield base
    proc.terminate()
    proc.wait(timeout=10)


# ---------- data helpers ----------

def auth_header(user_id: int) -> dict:
    return {"Authorization": f"Bearer {create_access_token({'sub': str(user_id)})}"}


@pytest.fixture
def make_user(db):
    counter = {"n": 0}

    def _make(is_admin: bool = False) -> tuple[User, dict]:
        counter["n"] += 1
        n = counter["n"]
        user = User(username=f"user{n}", email=f"user{n}@example.com", hashed_pw="x", is_admin=is_admin)
        db.add(user)
        db.flush()
        db.add(Cart(user_id=user.id))
        db.commit()
        return user, auth_header(user.id)

    return _make


@pytest.fixture
def make_product(db):
    def _make(inventory: int = 10, price: float = 9.99, name: str = "Widget", category: str = "misc") -> Product:
        p = Product(name=name, description="d", price=price, category=category, inventory=inventory)
        db.add(p)
        db.commit()
        return p

    return _make


@pytest.fixture
def add_to_cart(db):
    def _add(user: User, product: Product, quantity: int = 1) -> None:
        cart = db.query(Cart).filter(Cart.user_id == user.id).one()
        db.add(CartItem(cart_id=cart.id, product_id=product.id, quantity=quantity))
        db.commit()

    return _add


# ---------- Stripe webhook helpers ----------

def sign_payload(payload: bytes, secret: str = WEBHOOK_SECRET, timestamp: int | None = None) -> str:
    """Build a Stripe-Signature header exactly as Stripe does (HMAC-SHA256 over 't.payload')."""
    ts = int(time.time()) if timestamp is None else timestamp
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def stripe_event(event_id: str, event_type: str, obj: dict) -> bytes:
    return json.dumps(
        {"id": event_id, "object": "event", "type": event_type, "api_version": "2024-06-20",
         "data": {"object": obj}}
    ).encode()
