from app.models import User
from app.database import SessionLocal
import bcrypt

db = SessionLocal()

hashed_pw = bcrypt.hashpw("adminpassword".encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

admin_user = User(
    username="admin",
    email="admin@example.com",
    hashed_pw=hashed_pw,
    is_admin=True
)

db.add(admin_user)
db.commit()
db.close()