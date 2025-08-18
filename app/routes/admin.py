from fastapi import APIRouter, Depends, HTTPException, status
from app.auth_utils import get_current_user, require_admin
from sqlalchemy.orm import Session
from app.database import get_db
from app.schemas import ProductCreate, ProductBase, ProductUpdate
from app.models import Product

router = APIRouter(prefix="/admin")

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
def update_price(product_id: int, product_data: ProductUpdate, db: Session = Depends(get_db), admin_user = Depends(require_admin)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    
    product.price = product_data.price
    product.inventory = product_data.inventory

    db.commit()
    db.refresh(product)

    return {"message": "Product updated", "product": product}

