"""Admin inventory changes are relative and atomic, so they never overwrite concurrent checkout decrements."""

import threading

import httpx

from app.models import Order, Product

URL = "/api/admin/update-price"


def test_restock_concurrent_with_checkouts_loses_nothing(live_server, db, make_user, make_product, add_to_cart):
    start, buyers, restocks, per_restock = 30, 20, 10, 3
    product = make_product(inventory=start)
    pid = product.id  # read once: worker threads must not touch the shared test session
    _, admin_h = make_user(is_admin=True)
    buyer_headers = []
    for _ in range(buyers):
        user, h = make_user()
        add_to_cart(user, product, 1)
        buyer_headers.append(h)

    jobs = [("checkout", h) for h in buyer_headers] + [("restock", admin_h)] * restocks
    barrier = threading.Barrier(len(jobs))
    codes: list[tuple[str, int]] = [None] * len(jobs)

    def worker(i: int) -> None:
        kind, h = jobs[i]
        with httpx.Client(base_url=live_server, timeout=60) as c:
            barrier.wait()
            if kind == "checkout":
                r = c.post("/api/orders/checkout", headers=h)
            else:
                r = c.patch(URL, params={"product_id": pid}, json={"inventory_delta": per_restock}, headers=h)
            codes[i] = (kind, r.status_code)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(len(jobs))]
    [t.start() for t in threads]
    [t.join() for t in threads]

    assert all(code == 201 for kind, code in codes if kind == "checkout"), codes
    assert all(code == 200 for kind, code in codes if kind == "restock"), codes
    db.expire_all()
    assert db.query(Order).count() == buyers
    assert db.get(Product, pid).inventory == start - buyers + restocks * per_restock


def test_negative_delta_cannot_go_below_zero(client, db, make_user, make_product):
    product = make_product(inventory=2)
    _, h = make_user(is_admin=True)
    r = client.patch(URL, params={"product_id": product.id}, json={"inventory_delta": -3}, headers=h)
    assert r.status_code == 409, r.text
    db.expire_all()
    assert db.get(Product, product.id).inventory == 2

    r = client.patch(URL, params={"product_id": product.id}, json={"inventory_delta": -2, "price": 5}, headers=h)
    assert r.status_code == 200, r.text
    db.expire_all()
    p = db.get(Product, product.id)
    assert (p.inventory, float(p.price)) == (0, 5.0)


def test_absolute_inventory_field_rejected(client, make_user, make_product):
    product = make_product(inventory=2)
    _, h = make_user(is_admin=True)
    r = client.patch(URL, params={"product_id": product.id}, json={"inventory": 100}, headers=h)
    assert r.status_code == 422, r.text


def test_unknown_product_404(client, make_user):
    _, h = make_user(is_admin=True)
    r = client.patch(URL, params={"product_id": 999999}, json={"inventory_delta": 1}, headers=h)
    assert r.status_code == 404, r.text
