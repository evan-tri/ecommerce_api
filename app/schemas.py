from pydantic import BaseModel, EmailStr

class UserCreate(BaseModel):
    username: str
    email: EmailStr
    password: str

class LoginRequest(BaseModel):
    email: EmailStr
    password:str

class ProductBase(BaseModel):
    name: str
    description: str | None = None
    price: float
    inventory: int

class ProductOut(ProductBase):
    id: int

    class Config:
        orm_mode = True

class AddToCartRequest(BaseModel):
    product_id: int
    quantity: int = 1

class RemoveFromCartRequest(BaseModel):
    product_id: int

class ProductCreate(ProductBase):
    category: str
    inventory: int

class ProductUpdate(BaseModel):
    price: float | None = None
    inventory: int | None = None
