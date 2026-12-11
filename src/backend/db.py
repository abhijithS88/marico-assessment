from contextlib import contextmanager

import pymysql
import pymysql.cursors

from . import config


def connect():
    return pymysql.connect(
        **config.DB,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        autocommit=False,
    )


@contextmanager
def tx():
    """One connection + transaction per unit of work; commit on success."""
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
