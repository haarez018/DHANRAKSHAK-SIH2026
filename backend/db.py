from pathlib import Path
from sqlmodel import SQLModel, Session, create_engine

from backend.config import settings

_db_path = Path(settings.db_path)
_db_path.parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    f"sqlite:///{_db_path.as_posix()}",
    echo=False,
    connect_args={"check_same_thread": False},
)


def init_db() -> None:
    # Import registers models with SQLModel.metadata before create_all.
    from backend import models  # noqa: F401
    SQLModel.metadata.create_all(engine)


def get_session() -> Session:
    return Session(engine)
