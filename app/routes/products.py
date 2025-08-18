from fastapi import APIRouter, Depends, HTTPException, Query
from app.database import get_db
from sqlalchemy.orm import Session
from sqlalchemy import or_
from app.models import Product

router = APIRouter(prefix="/products", tags=["products"])

@router.get("/")
def list_products(db: Session = Depends(get_db)):
    return db.query(Product).all()

@router.get("/{product_id}")
def get_product(product_id: int, db: Session = Depends(get_db)):
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    
    return product

@router.get("/search")
def search_products(
    name: str = Query(None),
    category: str = Query(None),
    min_price: float = Query(None),
    max_price: float = Query(None),
    db: Session = Depends(get_db)
):
    query = db.query(Product)

    if name:
        query = query,filter(Product.name.ilike(f"%{name}%"))
    if category:
        query = query,filter(Product.category.ilike(f"%{category}%"))
    if min_price is not None:
        query = query.filter(Product.price >= min_price)
    if max_price is not None:
        query = query.filter(Product.price <= max_price)

    return query.all()