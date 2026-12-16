import psycopg
from app.config import get_database_url_pooled


def main() -> None:
    with psycopg.connect(get_database_url_pooled(), prepare_threshold=None) as conn:
        rows = conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = 'public' ORDER BY table_name"
        ).fetchall()
    print("Connected. Tables:", [r[0] for r in rows])


if __name__ == "__main__":
    main()
