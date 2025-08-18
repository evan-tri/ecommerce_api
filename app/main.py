from fastapi import FastAPI
from app.routes import users, auth, products, cart, checkout, admin
app = FastAPI()
app.include_router(users.router, prefix='/api')
app.include_router(auth.router, prefix='/api')
app.include_router(products.router, prefix='/api')
app.include_router(cart.router, prefix='/api')
app.include_router(checkout.router, prefix='/api')
app.include_router(admin.router, prefix='/api')