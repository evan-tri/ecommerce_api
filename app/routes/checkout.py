from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.auth_utils import get_current_user
from app.database import get_db
from app.models import Cart, CartItem
import stripe
import os
from dotenv import load_dotenv

load_dotenv()

stripe.api_key = os.getenv("STRIPE_SECRET_KEY")

router = APIRouter(prefix="/payment", tags=["payment"])

@router.post("/create-checkout-session")
def create_checkout_session(db: Session = Depends(get_db), user = Depends(get_current_user)):
    cart = db.query(Cart).filter(Cart.user_id == user.id, Cart.is_active == True).first()
    if not cart or not cart.items:
        raise HTTPException(status_code=400, detail="Cart is empty")
    
    line_items = []
    for item in cart.items:
        line_items.append({
            "price_data": {
                "currency": "usd",
                "product_data": {
                    "name": item.product.name,
                    "description": item.product.description,
                },
                "unit_amount": int(item.product.price * 100)
            },
            "quantity": item.quantity,
        })
    
    session = stripe.checkout.Session.create(
        payment_method_types=["card"],
        line_items = line_items,
        mode="payment",
        success_url="http://localhost:3000/success?session_id={CHECKOUT_SESSION_ID}",
        cancel_url="http://localhost:3000/cancel"
    )

    return {"checkout_url": session.url}