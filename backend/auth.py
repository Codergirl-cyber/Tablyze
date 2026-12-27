from dataclasses import dataclass
from functools import lru_cache
import logging
import os
from typing import Any

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt import InvalidTokenError, PyJWKClient, PyJWKClientError

logger = logging.getLogger(__name__)

ALLOWED_JWT_ALGORITHMS: tuple[str, ...] = ("ES256", "RS256")
JWKS_CACHE_TTL_SECONDS = 300
JWKS_TIMEOUT_SECONDS = 5

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthenticatedUser:
    id: str
    email: str | None = None
    role: str | None = None


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_supabase_auth_config() -> tuple[str, str]:
    supabase_url = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    if not supabase_url:
        raise _unauthorized("Authentication is not configured.")
    issuer = f"{supabase_url}/auth/v1"
    jwks_url = f"{issuer}/.well-known/jwks.json"
    return issuer, jwks_url


@lru_cache(maxsize=4)
def _get_jwk_client(jwks_url: str) -> PyJWKClient:
    return PyJWKClient(
        jwks_url,
        cache_jwk_set=True,
        lifespan=JWKS_CACHE_TTL_SECONDS,
        timeout=JWKS_TIMEOUT_SECONDS,
    )


def verify_supabase_jwt(token: str) -> AuthenticatedUser:
    issuer, jwks_url = get_supabase_auth_config()

    try:
        header = jwt.get_unverified_header(token)
        algorithm = header.get("alg")
        if algorithm not in ALLOWED_JWT_ALGORITHMS:
            raise _unauthorized("Invalid authentication token.")

        jwk_client = _get_jwk_client(jwks_url)
        signing_key = jwk_client.get_signing_key_from_jwt(token)

        payload: dict[str, Any] = jwt.decode(
            token,
            signing_key.key,
            algorithms=list(ALLOWED_JWT_ALGORITHMS),
            issuer=issuer,
            options={
                "require": ["exp", "sub", "iss"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_iss": True,
                "verify_aud": False,
            },
        )
    except HTTPException:
        raise
    except (InvalidTokenError, PyJWKClientError, ValueError) as exc:
        logger.warning("JWT verification failed (%s)", type(exc).__name__)
        raise _unauthorized("Invalid or expired authentication token.") from exc

    subject = payload.get("sub")
    if not isinstance(subject, str) or not subject.strip():
        raise _unauthorized("Invalid authentication token.")

    email = payload.get("email")
    role = payload.get("role")
    return AuthenticatedUser(
        id=subject.strip(),
        email=email.strip() if isinstance(email, str) and email.strip() else None,
        role=role.strip() if isinstance(role, str) and role.strip() else None,
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
) -> AuthenticatedUser:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("Authentication required.")

    token = credentials.credentials.strip()
    if not token:
        raise _unauthorized("Authentication required.")

    return verify_supabase_jwt(token)


RequireAuth = Depends(get_current_user)
