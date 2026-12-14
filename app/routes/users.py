from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth_utils import register_user
from app.database import get_db
from app.schemas import UserCreate

router = APIRouter()

@router.post("/register")
def register(user: UserCreate, db: Session = Depends(get_db)):
    return register_user(user.username, user.email, user.password, db)

