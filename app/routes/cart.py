from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.models import Cart, CartItem, Product
from app.schemas import AddToCartRequest, RemoveFromCartRequest  
from app.auth_utils import get_current_user
from app import models

router = APIRouter(prefix="/cart", tags=["cart"])

@router.post("/add")
def add_to_cart(request: AddToCartRequest, db: Session = Depends(get_db), user=Depends(get_current_user)):
    cart = db.query(Cart).filter(Cart.user_id == user.id).first()
    if not cart:
        cart = Cart(user_id=user.id)
        db.add(cart)
        db.commit()
        db.refresh(cart)
    
    product = db.query(Product).filter(Product.id == request.product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    
    cart_item = db.query(CartItem).filter_by(cart_id=cart.id, product_id=product.id).first()

    if cart_item:
        cart_item.quantity += request.quantity
    else:
        cart_item = CartItem(cart_id=cart.id, product_id=product.id, quantity=request.quantity)
        db.add(cart_item)

    db.commit()
    db.refresh(cart_item)
    """DEBUG
    items = db.query(CartItem).filter(CartItem.cart_id == cart.id).all()
    for item in items:
        print({
            "item_id": item.id,
            "product_id": item.product_id,
            "quantity": item.quantity,
            "product_name": item.product.name,
            "product_price": item.product.price
        })
    """
    return {"message": "Product added to cart"}

@router.delete("/remove")
def remove_from_cart(request: RemoveFromCartRequest, db:Session = Depends(get_db), user=Depends(get_current_user)):
    cart = db.query(models.Cart).filter_by(user_id=user.id, is_active=True).first()
    if not cart:
        raise HTTPException(status_code=404, detail="Cart not found")
    
    cart_item = db.query(models.CartItem).filter_by(cart_id=cart.id, product_id=request.product_id).first()
    if not cart_item:
        raise HTTPException(status_code=404, detail="Prouct not in cart")
    
    db.delete(cart_item)
    db.commit()
    return {"message": "Product removed from cart"}

@router.get("/view")
def view_cart(db: Session = Depends(get_db), user = Depends(get_current_user)):
    cart = db.query(Cart).filter(Cart.user_id == user.id, Cart.is_active == True).first()
    if not cart or not cart.items:
        return {"message": "Cart is empty"}
    
    cart_details = []
    
    for item in cart.items:
        cart_details.append({
            "product_id": item.product.id,
            "name": item.product.name,
            "description": item.product.description,
            "price": item.product.price,
            "quantity": item.quantity,
            "subtotal": item.product.price * item.quantity
        })

    total = sum(item["subtotal"] for item in cart_details)

    return {
        "items": cart_details,
        "total_price": total
    }
    
