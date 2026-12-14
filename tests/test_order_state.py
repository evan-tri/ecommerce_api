import pytest

from app.database import SessionLocal
from app.models import Order, Product
from app.order_state import IllegalTransition, OrderEvent, OrderStatus, apply_transition, next_state

S, E = OrderStatus, OrderEvent
ALLOWED = {
    (S.CREATED, E.PAY): S.PAID,
    (S.CREATED, E.CANCEL): S.CANCELLED,
    (S.PAID, E.SHIP): S.SHIPPED,
    (S.PAID, E.REFUND): S.REFUNDED,
    (S.SHIPPED, E.DELIVER): S.DELIVERED,
}

# Every pair written out explicitly: None means illegal.
EXPECTED = [
    # created
    ("created", "pay", "paid"), ("created", "ship", None), ("created", "deliver", None),
    ("created", "cancel", "cancelled"), ("created", "refund", None),
    # paid
    ("paid", "pay", None), ("paid", "ship", "shipped"), ("paid", "deliver", None),
    ("paid", "cancel", None), ("paid", "refund", "refunded"),
    # shipped
    ("shipped", "pay", None), ("shipped", "ship", None), ("shipped", "deliver", "delivered"),
    ("shipped", "cancel", None), ("shipped", "refund", None),
    # delivered
    ("delivered", "pay", None), ("delivered", "ship", None), ("delivered", "deliver", None),
    ("delivered", "cancel", None), ("delivered", "refund", None),
    # cancelled
    ("cancelled", "pay", None), ("cancelled", "ship", None), ("cancelled", "deliver", None),
    ("cancelled", "cancel", None), ("cancelled", "refund", None),
    # refunded
    ("refunded", "pay", None), ("refunded", "ship", None), ("refunded", "deliver", None),
    ("refunded", "cancel", None), ("refunded", "refund", None),
]


def test_table_covers_every_pair():
    assert len(EXPECTED) == len(OrderStatus) * len(OrderEvent) == 30
    assert {(s, e) for s, e, _ in EXPECTED} == {(s.value, e.value) for s in OrderStatus for e in OrderEvent}


@pytest.mark.parametrize("state,event,target", EXPECTED)
def test_transition_table(state, event, target):
    if target is None:
        with pytest.raises(IllegalTransition):
            next_state(state, event)
    else:
        assert next_state(state, event) == target


# ---------- API level ----------

def _order(client, make_user, make_product, add_to_cart, inventory=5, qty=2):
    user, h = make_user()
    product = make_product(inventory=inventory)
    add_to_cart(user, product, qty)
    r = client.post("/api/orders/checkout", headers=h)
    assert r.status_code == 201, r.text
    return user, h, product, r.json()["order_id"]


def _set_status(db, order_id, status):
    db.query(Order).filter(Order.id == order_id).update({"status": status})
    db.commit()


def test_admin_ship_and_deliver(client, db, make_user, make_product, add_to_cart):
    _, _, _, oid = _order(client, make_user, make_product, add_to_cart)
    _, admin = make_user(is_admin=True)
    _set_status(db, oid, "paid")
    r = client.post(f"/api/admin/orders/{oid}/ship", headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "shipped"
    r = client.post(f"/api/admin/orders/{oid}/deliver", headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "delivered"


def test_ship_created_order_conflict(client, make_user, make_product, add_to_cart):
    _, _, _, oid = _order(client, make_user, make_product, add_to_cart)
    _, admin = make_user(is_admin=True)
    assert client.post(f"/api/admin/orders/{oid}/ship", headers=admin).status_code == 409


def test_non_admin_forbidden(client, make_user, make_product, add_to_cart):
    _, h, _, oid = _order(client, make_user, make_product, add_to_cart)
    assert client.post(f"/api/admin/orders/{oid}/ship", headers=h).status_code == 403
    assert client.post(f"/api/admin/orders/{oid}/deliver", headers=h).status_code == 403


def test_user_cancel_restores_stock(client, db, make_user, make_product, add_to_cart):
    _, h, product, oid = _order(client, make_user, make_product, add_to_cart, inventory=5, qty=2)
    db.expire_all()
    assert db.get(Product, product.id).inventory == 3
    r = client.post(f"/api/orders/{oid}/cancel", headers=h)
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    db.expire_all()
    assert db.get(Product, product.id).inventory == 5


def test_cancel_paid_order_conflict(client, db, make_user, make_product, add_to_cart):
    _, h, product, oid = _order(client, make_user, make_product, add_to_cart)
    _set_status(db, oid, "paid")
    assert client.post(f"/api/orders/{oid}/cancel", headers=h).status_code == 409
    db.expire_all()
    assert db.get(Order, oid).status == "paid"


def test_other_users_order_is_404(client, make_user, make_product, add_to_cart):
    _, _, _, oid = _order(client, make_user, make_product, add_to_cart)
    _, other = make_user()
    assert client.post(f"/api/orders/{oid}/cancel", headers=other).status_code == 404
    assert client.get(f"/api/orders/{oid}", headers=other).status_code == 404


def test_stale_identity_map_does_not_bypass_state_check(client, db, make_user, make_product, add_to_cart):
    _, _, product, oid = _order(client, make_user, make_product, add_to_cart, inventory=5, qty=2)
    stale = db.get(Order, oid)  # session A caches the row as 'created'; keep a strong ref
    assert stale.status == "created"  # (the identity map is weak: without the ref it would be reloaded)

    b = SessionLocal()
    try:
        apply_transition(b, oid, OrderEvent.PAY)
        b.commit()
    finally:
        b.close()

    with pytest.raises(IllegalTransition):
        apply_transition(db, oid, OrderEvent.CANCEL)
    db.rollback()
    db.expire_all()
    assert db.get(Order, oid).status == "paid"
    assert db.get(Product, product.id).inventory == 3  # not restored
