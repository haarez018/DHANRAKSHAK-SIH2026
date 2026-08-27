from pathlib import Path

from sqlalchemy import event
from sqlmodel import SQLModel, Session, create_engine

from backend.config import settings

_db_path = Path(settings.db_path)
_db_path.parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    f"sqlite:///{_db_path.as_posix()}",
    echo=False,
    # timeout: wait (seconds) for a write lock instead of raising immediately —
    # FastAPI runs sync endpoints on a threadpool, so concurrent writes can race.
    connect_args={"check_same_thread": False, "timeout": 30},
)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_conn, _rec):
    # WAL lets reads proceed during a write and cuts "database is locked" errors;
    # busy_timeout backs up the connect-level timeout at the SQLite layer.
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA busy_timeout=30000")
    cur.close()


def init_db() -> None:
    # Import registers models with SQLModel.metadata before create_all.
    from backend import models  # noqa: F401
    SQLModel.metadata.create_all(engine)


def get_session() -> Session:
    return Session(engine)
