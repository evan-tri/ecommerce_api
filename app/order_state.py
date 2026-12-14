"""Order state machine.

Every status change (API, admin, Stripe webhook) goes through `apply_transition`.
Nothing else may assign `Order.status`.

    created --pay-----> paid --ship--> shipped --deliver--> delivered
    created --cancel--> cancelled
    paid    --refund--> refunded
"""

from enum import StrEnum

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import Order, Product


class OrderStatus(StrEnum):
    CREATED = "created"
    PAID = "paid"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"
    REFUNDED = "refunded"


class OrderEvent(StrEnum):
    PAY = "pay"
    SHIP = "ship"
    DELIVER = "deliver"
    CANCEL = "cancel"
    REFUND = "refund"


TRANSITIONS: dict[tuple[OrderStatus, OrderEvent], OrderStatus] = {
    (OrderStatus.CREATED, OrderEvent.PAY): OrderStatus.PAID,
    (OrderStatus.PAID, OrderEvent.SHIP): OrderStatus.SHIPPED,
    (OrderStatus.SHIPPED, OrderEvent.DELIVER): OrderStatus.DELIVERED,
    (OrderStatus.CREATED, OrderEvent.CANCEL): OrderStatus.CANCELLED,
    (OrderStatus.PAID, OrderEvent.REFUND): OrderStatus.REFUNDED,
}

# Entering these states returns the reserved stock (goods never left the warehouse).
RESTOCK_STATES = frozenset({OrderStatus.CANCELLED, OrderStatus.REFUNDED})


class IllegalTransition(Exception):
    def __init__(self, current: OrderStatus, event: OrderEvent):
        self.current = current
        self.event = event
        super().__init__(f"cannot apply '{event.value}' to an order in state '{current.value}'")


class OrderNotFound(Exception):
    pass


def next_state(current: OrderStatus | str, event: OrderEvent | str) -> OrderStatus:
    """Pure lookup: the state after `event`, or IllegalTransition."""
    current, event = OrderStatus(current), OrderEvent(event)
    try:
        return TRANSITIONS[(current, event)]
    except KeyError:
        raise IllegalTransition(current, event) from None


def apply_transition(db: Session, order_id: int, event: OrderEvent | str) -> Order:
    """Lock the order row, apply `event`, and run the side effects of the new state.

    Runs inside the caller's transaction; the caller commits. The row lock
    (SELECT ... FOR UPDATE) serialises concurrent transitions on one order,
    e.g. an admin "ship" racing a refund webhook.
    """
    # populate_existing: if the Order is already in the session (e.g. loaded for an ownership
    # check), overwrite its attributes with the row we just locked instead of trusting stale ones.
    order = db.query(Order).filter(Order.id == order_id).with_for_update().populate_existing().one_or_none()
    if order is None:
        raise OrderNotFound(order_id)

    new_status = next_state(order.status, event)
    order.status = new_status.value

    if new_status in RESTOCK_STATES:
        for item in sorted(order.items, key=lambda i: i.product_id):
            db.execute(
                update(Product)
                .where(Product.id == item.product_id)
                .values(inventory=Product.inventory + item.quantity)
                .execution_options(synchronize_session=False)
            )
    db.flush()
    return order
