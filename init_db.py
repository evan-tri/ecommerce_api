from app.database import engine
from app.db_init import init_db

if __name__ == "__main__":
    init_db(engine)
    print("database initialised")
