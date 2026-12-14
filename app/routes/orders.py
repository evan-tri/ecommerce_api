import logging
import os

import stripe
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import update
from sqlalchemy.orm import Session, selectinload

from app.auth_utils import get_current_user
from app.database import get_db
from app.models import Cart, CartItem, Order, OrderItem, Product
from app.order_state import IllegalTransition, OrderEvent, apply_transition

log = logging.getLogger(__name__)

router = APIRouter(prefix="/orders", tags=["orders"])

stripe.api_key = os.getenv("STRIPE_SECRET_KEY") or None
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:3000")


class OutOfStock(Exception):
    def __init__(self, product_id: int):
        self.product_id = product_id


def reserve_stock(db: Session, product_id: int, quantity: int) -> None:
    """Take `quantity` units of a product, or raise OutOfStock.

    One atomic conditional UPDATE: the stock check and the decrement are the same
    statement. PostgreSQL row-locks the product and re-evaluates the WHERE clause
    against the latest committed version, so concurrent checkouts cannot both see
    the last unit. Zero rows updated means "out of stock" (or no such product).
    The lock is held until the caller's transaction commits or rolls back.
    """
    result = db.execute(
        update(Product)
        .where(Product.id == product_id, Product.inventory >= quantity)
        .values(inventory=Product.inventory - quantity)
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise OutOfStock(product_id)


def _order_out(order: Order, checkout_url: str | None = None) -> dict:
    return {
        "order_id": order.id,
        "status": order.status,
        "total_cents": order.total_cents,
        "items": [
            {"product_id": i.product_id, "quantity": i.quantity, "unit_price_cents": i.unit_price_cents}
            for i in order.items
        ],
        "checkout_url": checkout_url,
    }


def _create_stripe_session(order: Order, products: dict[int, Product]) -> stripe.checkout.Session:
    line_items = [
        {
            "price_data": {
                "currency": "usd",
                "product_data": {"name": products[i.product_id].name},
                "unit_amount": i.unit_price_cents,
            },
            "quantity": i.quantity,
        }
        for i in order.items
    ]
    return stripe.checkout.Session.create(
        mode="payment",
        line_items=line_items,
        client_reference_id=str(order.id),
        metadata={"order_id": str(order.id)},
        payment_intent_data={"metadata": {"order_id": str(order.id)}},
        success_url=f"{FRONTEND_URL}/success?session_id={{CHECKOUT_SESSION_ID}}",
        cancel_url=f"{FRONTEND_URL}/cancel",
    )


@router.post("/checkout", status_code=status.HTTP_201_CREATED)
def checkout(db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Turn the user's cart into an order, reserving stock.

    Stock reservation, order creation and emptying the cart happen in ONE
    transaction: if any item is out of stock, nothing is written.
    The Stripe call happens after commit so no row lock is held during network I/O.
    """
    cart = (
        db.query(Cart)
        .options(selectinload(Cart.items).selectinload(CartItem.product))
        .filter(Cart.user_id == user.id, Cart.is_active.is_(True))
        # Lock the cart: a second concurrent checkout by the same user waits, then sees an empty cart.
        .with_for_update(of=Cart)
        .first()
    )
    if not cart or not cart.items:
        raise HTTPException(status_code=400, detail="Cart is empty")

    products = {item.product_id: item.product for item in cart.items}
    order = Order(user_id=user.id, status="created", total_cents=0)
    try:
        # Fixed product order => concurrent multi-item checkouts lock rows in the same order (no deadlock).
        for item in sorted(cart.items, key=lambda i: i.product_id):
            if item.quantity is None or item.quantity <= 0:
                raise HTTPException(status_code=400, detail="Invalid quantity in cart")
            reserve_stock(db, item.product_id, item.quantity)
            unit_cents = round(products[item.product_id].price * 100)
            order.items.append(
                OrderItem(product_id=item.product_id, quantity=item.quantity, unit_price_cents=unit_cents)
            )
            order.total_cents += unit_cents * item.quantity
        db.add(order)
        for item in cart.items:
            db.delete(item)
        db.commit()
    except OutOfStock as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=f"Insufficient stock for product {exc.product_id}") from None
    except HTTPException:
        db.rollback()
        raise

    checkout_url = None
    if stripe.api_key:
        try:
            session = _create_stripe_session(order, products)
        except stripe.StripeError:
            log.exception("stripe session creation failed for order %s", order.id)
            apply_transition(db, order.id, OrderEvent.CANCEL)  # releases the reserved stock
            db.commit()
            raise HTTPException(status_code=502, detail="Payment provider unavailable") from None
        order.stripe_session_id = session.id
        db.commit()
        checkout_url = session.url

    db.refresh(order)
    return _order_out(order, checkout_url)


def _get_own_order(db: Session, order_id: int, user) -> Order:
    order = db.get(Order, order_id)
    if order is None or order.user_id != user.id:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


@router.get("/{order_id}")
def get_order(order_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return _order_out(_get_own_order(db, order_id, user))


@router.post("/{order_id}/cancel")
def cancel_order(order_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _get_own_order(db, order_id, user)
    try:
        order = apply_transition(db, order_id, OrderEvent.CANCEL)
    except IllegalTransition as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    session_id = order.stripe_session_id
    if session_id and stripe.api_key:
        # Close the payment page before committing, so a cancelled order cannot be paid afterwards.
        try:
            stripe.checkout.Session.expire(session_id)
        except stripe.StripeError:
            db.rollback()
            log.exception("could not expire stripe session for order %s", order_id)
            raise HTTPException(status_code=502, detail="Payment provider unavailable, try again") from None
    db.commit()
    return _order_out(order)
