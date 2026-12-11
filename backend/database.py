from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker
from config import DATABASE_URL

engine = create_engine(
    DATABASE_URL,
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {}
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    import models.database_models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _apply_migrations()


def _apply_migrations():
    """Applies additive schema migrations to an existing SQLite database.

    Uses ADD COLUMN IF NOT EXISTS semantics via a try/except so this is safe
    to run on every startup and is a no-op when the column already exists.
    """
    migrations = [
        "ALTER TABLE analyses ADD COLUMN limitations TEXT",
    ]
    with engine.connect() as conn:
        for stmt in migrations:
            try:
                conn.execute(__import__("sqlalchemy").text(stmt))
                conn.commit()
            except Exception:
                # Column already exists or table doesn't exist yet — both are fine.
                pass
