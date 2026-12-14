from pydantic import BaseModel, ConfigDict, EmailStr, Field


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
    model_config = ConfigDict(from_attributes=True)

    id: int
    category: str | None = None

class AddToCartRequest(BaseModel):
    product_id: int
    quantity: int = Field(1, gt=0, le=1000)

class RemoveFromCartRequest(BaseModel):
    product_id: int

class ProductCreate(ProductBase):
    category: str
    inventory: int

class ProductUpdate(BaseModel):
    # Inventory changes are relative (restock +n, write-off -n) and applied atomically, so they compose with
    # concurrent checkout decrements. An absolute "set inventory to X" would overwrite them (lost update).
    model_config = ConfigDict(extra="forbid")

    price: float | None = Field(None, ge=0)
    inventory_delta: int | None = None
