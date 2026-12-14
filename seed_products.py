from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Product

example_products = [
    {
        "name": "Vintage Helmut Lang Painter Jeans",
        "description": "Original early-2000s Helmut Lang denim with paint splatter detail and straight-leg cut.",
        "price": 725.00,
        "category": "Jeans",
        "inventory": 3
    },
    {
        "name": "Raf Simons 'Consumed' Hoodie (2003)",
        "description": (
            "Iconic archival hoodie from the 'Consumed' collection featuring oversized fit and graphic print."
        ),
        "price": 1200.00,
        "category": "Hoodies",
        "inventory": 1
    },
    {
        "name": "Comme des Garçons Homme Plus Blazer (1995)",
        "description": "Structured black blazer with deconstructed seams and asymmetrical lapel.",
        "price": 850.00,
        "category": "Blazers",
        "inventory": 2
    },
    {
        "name": "Maison Margiela Tabi Boots",
        "description": "Signature split-toe boots in black leather from Maison Martin Margiela.",
        "price": 980.00,
        "category": "Footwear",
        "inventory": 4
    },
    {
        "name": "Undercover Scab Graphic Tee (2003)",
        "description": "Rare T-shirt from the 'Scab' collection with distressed finish and screen-printed artwork.",
        "price": 450.00,
        "category": "Tops",
        "inventory": 5
    },
    {
        "name": "Yohji Yamamoto Pour Homme Wool Trousers",
        "description": "Wide-leg high-waisted wool trousers with exaggerated pleats and relaxed silhouette.",
        "price": 600.00,
        "category": "Trousers",
        "inventory": 3
    }
]

def seed_products():
    db: Session = SessionLocal()
    for data in example_products:
        product = Product(**data)
        db.add(product)
    db.commit()
    db.close()

seed_products()
