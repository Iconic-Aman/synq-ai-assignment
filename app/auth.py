import hashlib
from dataclasses import dataclass
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.db import get_conn

_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class Identity:
    company: str
    role: str


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_identity(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> Identity:
    if creds is None or not creds.credentials:
        raise HTTPException(status_code=401, detail="missing_token")
    with get_conn() as conn:
        row = conn.execute(
            "SELECT company, role FROM api_credentials WHERE token_hash = %s",
            (hash_token(creds.credentials),),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=401, detail="invalid_token")
    return Identity(company=row[0], role=row[1])


def require_roles(*roles: str):
    def _dep(identity: Identity = Depends(get_identity)) -> Identity:
        if identity.role not in roles:
            raise HTTPException(status_code=403, detail="forbidden_role")
        return identity

    return _dep
