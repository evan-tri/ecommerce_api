import threading

import httpx
import pytest
from conftest import sign_payload, stripe_event

from app.models import Order, ProcessedStripeEvent, Product

URL = "/api/payment/webhook"


@pytest.fixture
def order(client, make_user, make_product, add_to_cart):
    user, h = make_user()
    product = make_product(inventory=5)
    add_to_cart(user, product, 2)
    r = client.post("/api/orders/checkout", headers=h)
    assert r.status_code == 201, r.text
    return {"id": r.json()["order_id"], "product_id": product.id}


def post(client, payload: bytes, sig: str | None = None):
    if sig is None:
        sig = sign_payload(payload)
    return client.post(URL, content=payload, headers={"stripe-signature": sig, "content-type": "application/json"})


def paid_event(order_id, event_id="evt_paid", pi="pi_x"):
    return stripe_event(event_id, "checkout.session.completed", {
        "id": "cs_1", "object": "checkout.session", "client_reference_id": str(order_id),
        "payment_status": "paid", "payment_intent": pi})


def refund_event(order_id, event_id="evt_refund", pi="pi_unknown", refunded=True):
    return stripe_event(event_id, "charge.refunded", {
        "id": "ch_1", "object": "charge", "payment_intent": pi, "refunded": refunded,
        "metadata": {"order_id": str(order_id)}})


def expired_event(order_id, event_id="evt_exp"):
    return stripe_event(event_id, "checkout.session.expired", {
        "id": "cs_1", "object": "checkout.session", "client_reference_id": str(order_id)})


def status(db, order_id):
    db.expire_all()
    return db.get(Order, order_id).status


def stock(db, product_id):
    db.expire_all()
    return db.get(Product, product_id).inventory


def event_count(db):
    db.expire_all()
    return db.query(ProcessedStripeEvent).count()


def test_valid_event_marks_paid(client, db, order):
    r = post(client, paid_event(order["id"]))
    assert r.status_code == 200, r.text
    assert status(db, order["id"]) == "paid"
    assert event_count(db) == 1


def test_same_event_twice_applied_once(client, db, order):
    payload = paid_event(order["id"])
    assert post(client, payload).status_code == 200
    assert post(client, payload).status_code == 200
    assert status(db, order["id"]) == "paid"
    assert event_count(db) == 1


def test_tampered_payload_rejected(client, db, order):
    good = paid_event(order["id"])
    sig = sign_payload(good)
    tampered = good.replace(b'"paid"', b'"paid" ')
    assert tampered != good
    assert post(client, tampered, sig).status_code == 400
    assert status(db, order["id"]) == "created"
    assert event_count(db) == 0


def test_missing_signature_rejected(client, db, order):
    r = client.post(URL, content=paid_event(order["id"]), headers={"content-type": "application/json"})
    assert r.status_code == 400
    assert status(db, order["id"]) == "created"


def test_wrong_secret_rejected(client, db, order):
    payload = paid_event(order["id"])
    assert post(client, payload, sign_payload(payload, secret="whsec_other")).status_code == 400
    assert status(db, order["id"]) == "created"
    assert event_count(db) == 0


def test_refund_before_payment_is_retried_later(client, db, order):
    refund = refund_event(order["id"])
    r = post(client, refund)
    assert r.status_code == 409
    assert status(db, order["id"]) == "created"
    assert event_count(db) == 0  # not recorded, so the retry is processed

    assert post(client, paid_event(order["id"])).status_code == 200
    r = post(client, refund)
    assert r.status_code == 200, r.text
    assert status(db, order["id"]) == "refunded"
    assert stock(db, order["product_id"]) == 5  # 3 left after checkout, +2 restored


def test_expired_cancels_created_order_and_restocks(client, db, order):
    assert stock(db, order["product_id"]) == 3
    assert post(client, expired_event(order["id"])).status_code == 200
    assert status(db, order["id"]) == "cancelled"
    assert stock(db, order["product_id"]) == 5


def test_expired_after_paid_is_ignored(client, db, order):
    assert post(client, paid_event(order["id"])).status_code == 200
    r = post(client, expired_event(order["id"]))
    assert r.status_code == 200
    assert status(db, order["id"]) == "paid"
    assert stock(db, order["product_id"]) == 3


def test_partial_refund_leaves_order_paid(client, db, order):
    assert post(client, paid_event(order["id"])).status_code == 200
    r = post(client, refund_event(order["id"], event_id="evt_partial", refunded=False))
    assert r.status_code == 200, r.text
    assert status(db, order["id"]) == "paid"
    assert stock(db, order["product_id"]) == 3


def test_full_refund_on_paid_order_refunds(client, db, order):
    assert post(client, paid_event(order["id"])).status_code == 200
    r = post(client, refund_event(order["id"], event_id="evt_full", refunded=True))
    assert r.status_code == 200, r.text
    assert status(db, order["id"]) == "refunded"
    assert stock(db, order["product_id"]) == 5


def test_same_event_concurrently_applied_once(live_server, db, order):
    payload = paid_event(order["id"], event_id="evt_conc")
    sig = sign_payload(payload)
    n = 10
    barrier = threading.Barrier(n)
    codes = [None] * n

    def worker(i):
        with httpx.Client(base_url=live_server, timeout=60) as c:
            barrier.wait()
            codes[i] = c.post(URL, content=payload, headers={
                "stripe-signature": sig, "content-type": "application/json"}).status_code

    ts = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert codes == [200] * n, codes
    assert status(db, order["id"]) == "paid"
    assert event_count(db) == 1
