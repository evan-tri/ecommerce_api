"""Stripe webhook: signature-verified, idempotent, and routed through the order state machine."""

import logging
import os

import stripe
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Order, ProcessedStripeEvent
from app.order_state import (
    IllegalTransition,
    OrderEvent,
    OrderNotFound,
    OrderStatus,
    apply_transition,
)

log = logging.getLogger(__name__)

router = APIRouter(prefix="/payment", tags=["payment"])


class RetryLater(Exception):
    """The event cannot be applied yet (e.g. a refund before its payment). Stripe will retry."""


def _order_id_from(obj) -> int | None:
    raw = obj.get("client_reference_id") or (obj.get("metadata") or {}).get("order_id")
    try:
        return int(raw) if raw is not None else None
    except (TypeError, ValueError):
        return None


def _on_session_completed(db: Session, obj) -> None:
    if obj.get("payment_status") != "paid":
        return  # async payment methods: wait for checkout.session.async_payment_succeeded
    order_id = _order_id_from(obj)
    if order_id is None:
        log.warning("checkout.session.completed without order id")
        return
    order = apply_transition(db, order_id, OrderEvent.PAY)
    order.stripe_payment_intent_id = obj.get("payment_intent")


def _on_session_expired(db: Session, obj) -> None:
    order_id = _order_id_from(obj)
    if order_id is not None:
        apply_transition(db, order_id, OrderEvent.CANCEL)


def _on_charge_refunded(db: Session, obj) -> None:
    if not obj.get("refunded"):
        # Partial refund: Stripe sends charge.refunded for those too. The order stays paid.
        log.info("partial refund on %s, order unchanged", obj.get("payment_intent"))
        return
    order = None
    if obj.get("payment_intent"):
        order = db.query(Order).filter(Order.stripe_payment_intent_id == obj["payment_intent"]).one_or_none()
    if order is None:
        order_id = _order_id_from(obj)
        order = db.get(Order, order_id) if order_id is not None else None
    if order is None:
        raise RetryLater("refund for an order whose payment is not recorded yet")
    if order.status == OrderStatus.CREATED.value:
        raise RetryLater("refund arrived before the payment event")
    apply_transition(db, order.id, OrderEvent.REFUND)


HANDLERS = {
    "checkout.session.completed": _on_session_completed,
    "checkout.session.async_payment_succeeded": _on_session_completed,
    "checkout.session.expired": _on_session_expired,
    "charge.refunded": _on_charge_refunded,
}


def _is_event_id_violation(exc: IntegrityError) -> bool:
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None) == "processed_stripe_events_event_id_key"


def process_event(db: Session, event) -> str:
    """Apply one verified event exactly once. Returns 'processed', 'duplicate' or 'ignored'.

    The event-ID insert and the order update share one transaction: either both
    commit or neither does. A replay hits the unique constraint and is a no-op.
    Concurrent duplicate deliveries block on the unique index until the first
    commits, then fail with IntegrityError.
    """
    event_id, event_type = event["id"], event["type"]
    try:
        db.add(ProcessedStripeEvent(event_id=event_id, event_type=event_type))
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        if _is_event_id_violation(exc):
            return "duplicate"
        raise

    handler = HANDLERS.get(event_type)
    outcome = "processed"
    if handler is not None:
        try:
            handler(db, event["data"]["object"])
        except (RetryLater, OrderNotFound):
            db.rollback()  # do not record the event: the retry must be processed
            raise RetryLater() from None
        except IllegalTransition as exc:
            # Stale or superseded event (e.g. session expired after it was paid).
            # Record it so Stripe stops retrying, but change nothing.
            db.rollback()
            db.add(ProcessedStripeEvent(event_id=event_id, event_type=event_type))
            if exc.event in (OrderEvent.PAY, OrderEvent.REFUND):
                # Money moved in Stripe but the order cannot follow (paid after cancel, refund after ship).
                log.error("NEEDS MANUAL ACTION: event %s (%s): %s", event_id, event_type, exc)
            else:
                log.warning("ignored event %s (%s): %s", event_id, event_type, exc)
            outcome = "ignored"
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _is_event_id_violation(exc):
            return "duplicate"  # a concurrent delivery of this event committed first
        raise  # any other constraint: 500, so Stripe retries rather than dropping the event
    return outcome


@router.post("/webhook")
async def stripe_webhook(request: Request, db: Session = Depends(get_db)):
    secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if not secret:
        log.error("STRIPE_WEBHOOK_SECRET is not configured")
        raise HTTPException(status_code=503, detail="Webhook not configured")

    payload = await request.body()
    signature = request.headers.get("stripe-signature")
    if not signature:
        raise HTTPException(status_code=400, detail="Missing signature")
    try:
        event = stripe.Webhook.construct_event(payload, signature, secret)
    except (ValueError, stripe.SignatureVerificationError):
        raise HTTPException(status_code=400, detail="Invalid signature") from None

    try:
        outcome = await run_in_threadpool(process_event, db, event)
    except RetryLater:
        # Non-2xx makes Stripe redeliver later, by which time the earlier event has landed.
        raise HTTPException(status_code=409, detail="Event cannot be applied yet") from None
    return {"status": outcome}
