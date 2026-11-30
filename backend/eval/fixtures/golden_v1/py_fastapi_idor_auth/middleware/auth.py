import hmac
import hashlib
import base64
import json
import os
from dataclasses import dataclass

SECRET_KEY = os.environ.get("APP_JWT_SECRET", "dev-only-secret-from-env")


@dataclass
class CurrentUser:
    id: str
    role: str


def verify_bearer_token(auth_header: str) -> CurrentUser:
    if not auth_header or not auth_header.startswith("Bearer "):
        raise PermissionError("Missing token")
    token = auth_header.split(" ", 1)[1]
    parts = token.split(".")
    if len(parts) != 2:
        raise PermissionError("Malformed token")
    payload_b64, sig = parts
    expected = hmac.new(SECRET_KEY.encode(), payload_b64.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, sig):
        raise PermissionError("Invalid signature")
    data = json.loads(base64.urlsafe_b64decode(payload_b64 + "==").decode())
    return CurrentUser(id=str(data["sub"]), role=str(data.get("role", "user")))
