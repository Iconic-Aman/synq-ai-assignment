import secrets
import psycopg
from app.auth import hash_token
from app.config import get_database_url_pooled

IDENTITIES = [
    ("alder", "feed", "alder_feed"),
    ("alder", "operations", "alder_operations"),
    ("alder", "finance", "alder_finance"),
    ("birch", "feed", "birch_feed"),
    ("birch", "operations", "birch_operations"),
    ("birch", "finance", "birch_finance"),
]


def main() -> None:
    labels = [label for _, _, label in IDENTITIES]
    tokens: list[tuple[str, str]] = []
    with psycopg.connect(get_database_url_pooled(), prepare_threshold=None) as conn:
        with conn.transaction():
            conn.execute("DELETE FROM api_credentials WHERE label = ANY(%s)", (labels,))
            for company, role, label in IDENTITIES:
                token = secrets.token_urlsafe(32)
                conn.execute(
                    "INSERT INTO api_credentials (token_hash, company, role, label) "
                    "VALUES (%s, %s, %s, %s)",
                    (hash_token(token), company, role, label),
                )
                tokens.append((label, token))
    for label, token in tokens:
        print(f"{label}={token}")


if __name__ == "__main__":
    main()
