"""Concurrent checkouts against the real app (uvicorn subprocess) and real PostgreSQL."""

import threading

import httpx

from app.models import Order, Product


def _fire(base: str, headers_list: list[dict]) -> list[int]:
    barrier = threading.Barrier(len(headers_list))
    codes: list[int | None] = [None] * len(headers_list)

    def worker(i: int) -> None:
        with httpx.Client(base_url=base, timeout=60) as c:
            barrier.wait()
            codes[i] = c.post("/api/orders/checkout", headers=headers_list[i]).status_code

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(headers_list))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return codes


def test_no_oversell_last_items(live_server, db, make_user, make_product, add_to_cart):
    stock, buyers = 5, 20
    product = make_product(inventory=stock)
    headers = []
    for _ in range(buyers):
        user, h = make_user()
        add_to_cart(user, product, 1)
        headers.append(h)

    codes = _fire(live_server, headers)

    db.expire_all()
    final_stock = db.get(Product, product.id).inventory
    orders = db.query(Order).count()
    assert codes.count(201) == stock, f"expected exactly {stock} successes, got {codes.count(201)}: {sorted(codes)}"
    assert codes.count(409) == buyers - stock, f"unexpected codes: {sorted(codes)}"
    assert final_stock == 0, f"stock should end at 0, got {final_stock}"
    assert orders == stock, f"expected {stock} orders, got {orders}"


def test_no_oversell_multi_product_multi_quantity(live_server, db, make_user, make_product, add_to_cart):
    a = make_product(inventory=10, name="A")
    b = make_product(inventory=7, name="B")
    buyers = 12
    headers = []
    for _ in range(buyers):
        user, h = make_user()
        add_to_cart(user, a, 2)
        add_to_cart(user, b, 1)
        headers.append(h)

    codes = _fire(live_server, headers)

    db.expire_all()
    sa, sb = db.get(Product, a.id).inventory, db.get(Product, b.id).inventory
    ok = codes.count(201)
    assert set(codes) <= {201, 409}, f"no 500s/deadlocks allowed: {sorted(codes)}"
    assert sa >= 0 and sb >= 0, f"negative stock: a={sa} b={sb}"
    assert ok == min(10 // 2, 7), f"expected exactly 5 successes, got {ok}: {sorted(codes)}"
    assert sa == 10 - 2 * ok and sb == 7 - ok, f"stock mismatch: a={sa} b={sb} ok={ok}"
    assert db.query(Order).count() == ok


def test_same_user_concurrent_checkouts_one_order(live_server, db, make_user, make_product, add_to_cart):
    product = make_product(inventory=10)
    user, h = make_user()
    add_to_cart(user, product, 2)
    n = 5
    codes = []
    barrier = threading.Barrier(n)
    lock = threading.Lock()

    def worker():
        with httpx.Client(base_url=live_server, timeout=60) as c:
            barrier.wait()
            r = c.post("/api/orders/checkout", headers=h)
            with lock:
                codes.append((r.status_code, r.text))

    ts = [threading.Thread(target=worker) for _ in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]

    assert sorted(c for c, _ in codes) == [201] + [400] * (n - 1), codes
    assert all("Cart is empty" in t for c, t in codes if c == 400), codes
    db.expire_all()
    assert db.get(Product, product.id).inventory == 8
    assert db.query(Order).count() == 1
