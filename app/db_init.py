from sqlalchemy import text

from app import models  # noqa: F401  (registers tables on Base.metadata)
from app.database import Base


def init_db(engine) -> None:
    """Create extensions and tables. Safe to run repeatedly."""
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    Base.metadata.create_all(bind=engine)
