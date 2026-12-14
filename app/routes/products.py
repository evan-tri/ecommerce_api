from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Product
from app.schemas import ProductOut

router = APIRouter(prefix="/products", tags=["products"])


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


@router.get("/", response_model=list[ProductOut])
def list_products(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    return db.query(Product).order_by(Product.id).limit(limit).offset(offset).all()


# Declared before /{product_id}, otherwise "search" is parsed as a product id.
@router.get("/search", response_model=list[ProductOut])
def search_products(
    name: str | None = Query(None, min_length=1, max_length=100),
    category: str | None = Query(None, max_length=100),
    min_price: float | None = Query(None, ge=0),
    max_price: float | None = Query(None, ge=0),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    """Case-insensitive substring search on name (served by the pg_trgm GIN index)."""
    query = db.query(Product)
    if name:
        query = query.filter(Product.name.ilike(f"%{_escape_like(name)}%", escape="\\"))
    if category:
        query = query.filter(Product.category.ilike(_escape_like(category), escape="\\"))
    if min_price is not None:
        query = query.filter(Product.price >= min_price)
    if max_price is not None:
        query = query.filter(Product.price <= max_price)
    return query.order_by(Product.id).limit(limit).offset(offset).all()


@router.get("/{product_id}", response_model=ProductOut)
def get_product(product_id: int, db: Session = Depends(get_db)):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=404, detail="Product not found")
    return product
