"""Password policy (spec item 1.2), applied whenever a password is SET:
user creation, self-service change, super-admin reset. Never applied
retroactively to stored hashes.

Rules (values from settings):
  - at least password_min_length characters, at most MAX_LENGTH
    (an upper bound keeps Argon2 hashing cost bounded per request),
  - at least password_min_classes of: lowercase, uppercase, digit, symbol,
  - must not contain the username (case-insensitive).
"""
from fastapi import HTTPException, status

from app.core.config import settings

MAX_LENGTH = 128


def password_problems(password: str, username: str | None = None) -> list[str]:
    problems: list[str] = []
    if len(password) < settings.password_min_length:
        problems.append(f"at least {settings.password_min_length} characters")
    if len(password) > MAX_LENGTH:
        problems.append(f"at most {MAX_LENGTH} characters")
    classes = sum([
        any(c.islower() for c in password),
        any(c.isupper() for c in password),
        any(c.isdigit() for c in password),
        any(not c.isalnum() for c in password),
    ])
    if classes < settings.password_min_classes:
        problems.append(
            f"at least {settings.password_min_classes} of: lowercase, uppercase, digit, symbol"
        )
    if username and len(username) >= 3 and username.lower() in password.lower():
        problems.append("must not contain the username")
    return problems


def enforce_password_policy(password: str, username: str | None = None) -> None:
    problems = password_problems(password, username)
    if problems:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Password does not meet the policy: " + "; ".join(problems),
        )
