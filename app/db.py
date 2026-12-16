from collections.abc import Iterator
from contextlib import contextmanager
from psycopg import Connection
from psycopg_pool import ConnectionPool
from app.config import get_database_url_pooled

_pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            conninfo=get_database_url_pooled(),
            min_size=1,
            max_size=10,
            kwargs={"prepare_threshold": None},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def get_conn() -> Iterator[Connection]:
    with get_pool().connection() as conn:
        yield conn
