import os
from dotenv import load_dotenv

load_dotenv()


def get_database_url_pooled() -> str:
    url = os.getenv("DATABASE_URL_POOLED")
    if not url:
        raise RuntimeError("DATABASE_URL_POOLED is not set")
    return url
