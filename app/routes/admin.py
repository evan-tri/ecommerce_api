from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.auth_utils import require_admin
from app.database import get_db
from app.models import Product
from app.order_state import (
    IllegalTransition,
    OrderEvent,
    OrderNotFound,
    apply_transition,
)
from app.schemas import ProductCreate, ProductUpdate

router = APIRouter(prefix="/admin", tags=["admin"])

@router.post("/add-product")
def add_product(product: ProductCreate, db: Session = Depends(get_db), admin_user = Depends(require_admin)):
    existing = db.query(Product).filter(Product.name == product.name).first()
    if existing:
        raise HTTPException(status_code=400, detail="Product with this name already exists")

    new_product = Product(
        name=product.name,
        description=product.description,
        price=product.price,
        category=product.category,
        inventory=product.inventory
    )

    db.add(new_product)
    db.commit()
    db.refresh(new_product)

    return {
        "id": new_product.id,
        "message": "Product created successfully"
    }

@router.delete("/remove-product")
def delete_product(product_id: int, db: Session = Depends(get_db), admin_user = Depends(require_admin)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    db.delete(product)
    db.commit()
    return {"message": "Product deleted"}

@router.patch("/update-price")
def update_price(
    product_id: int,
    product_data: ProductUpdate,
    db: Session = Depends(get_db),
    admin_user=Depends(require_admin),
):
    values = {}
    if product_data.price is not None:
        values["price"] = product_data.price
    if product_data.inventory_delta:
        values["inventory"] = Product.inventory + product_data.inventory_delta

    if values:
        # One atomic UPDATE: the delta is applied to the current row value, never to a stale read, and the
        # WHERE clause refuses to take stock below zero (same pattern as checkout's decrement).
        delta = product_data.inventory_delta or 0
        result = db.execute(
            update(Product)
            .where(Product.id == product_id, Product.inventory + delta >= 0)
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            db.rollback()
            if db.get(Product, product_id) is None:
                raise HTTPException(status_code=404, detail="Product not found")
            raise HTTPException(status_code=409, detail="Inventory cannot go below zero")
        db.commit()

    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")

    return {"message": "Product updated", "product": product}



def _admin_transition(db: Session, order_id: int, event: OrderEvent) -> dict:
    try:
        order = apply_transition(db, order_id, event)
    except OrderNotFound:
        db.rollback()
        raise HTTPException(status_code=404, detail="Order not found") from None
    except IllegalTransition as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    db.commit()
    return {"order_id": order.id, "status": order.status}


@router.post("/orders/{order_id}/ship")
def ship_order(order_id: int, db: Session = Depends(get_db), admin_user=Depends(require_admin)):
    return _admin_transition(db, order_id, OrderEvent.SHIP)


@router.post("/orders/{order_id}/deliver")
def deliver_order(order_id: int, db: Session = Depends(get_db), admin_user=Depends(require_admin)):
    return _admin_transition(db, order_id, OrderEvent.DELIVER)
