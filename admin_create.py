import bcrypt

from app.database import SessionLocal
from app.models import User

db = SessionLocal()

hashed_pw = bcrypt.hashpw(b"adminpassword", bcrypt.gensalt()).decode('utf-8')

admin_user = User(
    username="admin",
    email="admin@example.com",
    hashed_pw=hashed_pw,
    is_admin=True
)

db.add(admin_user)
db.commit()
db.close()
