import json
import os
import sys
from pathlib import Path
import httpx
from dotenv import load_dotenv

load_dotenv()


def _get_tokens() -> dict[str, str]:
    tokens = {
        "alder_feed": os.getenv("ALDER_FEED_TOKEN") or os.getenv("alder_feed", ""),
        "birch_feed": os.getenv("BIRCH_FEED_TOKEN") or os.getenv("birch_feed", ""),
    }
    if not all(tokens.values()):
        raise RuntimeError("ALDER_FEED_TOKEN/alder_feed and BIRCH_FEED_TOKEN/birch_feed must be set")
    return tokens


def main() -> None:
    base_url = os.getenv("BASE_URL")
    if not base_url:
        raise RuntimeError("BASE_URL is not set")
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "events.jsonl")
    tokens = _get_tokens()

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=10.0) as client:
        for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            record = json.loads(line)
            token = tokens[record["feed"]]
            ev = record["event"]
            resp = client.post("/events", json=ev, headers={"Authorization": f"Bearer {token}"})
            print(f"{idx}: {ev.get('event_id')} -> {resp.status_code} {resp.text}")


if __name__ == "__main__":
    main()
