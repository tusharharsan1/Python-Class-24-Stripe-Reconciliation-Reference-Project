import asyncio
import logging
from typing import Annotated

import jwt
from fastapi import Depends, Header
from jwt import PyJWKClient

from app.core.config import settings
from app.core.errors import AuthServiceError, ForbiddenError, NotAuthenticatedError

log = logging.getLogger("uvicorn.error")
keys = PyJWKClient(settings.auth_jwks_url)  # reads the key list of the user service, and keeps it for 5 minutes


async def current_user(authorization: Annotated[str | None, Header()] = None) -> dict:
    """Check the token here, with the public key. No call to the user service for each request."""
    if authorization is None or not authorization.startswith("Bearer "):
        raise NotAuthenticatedError("Not authenticated")
    token = authorization.removeprefix("Bearer ")
    try:
        key = await asyncio.to_thread(keys.get_signing_key_from_jwt, token)  # a call on the web: not on the event loop
        return jwt.decode(
            token,
            key,
            algorithms=["RS256"],  # we choose the algorithm, never the token
            audience=settings.auth_audience,  # the token must be for this API
            issuer=settings.auth_issuer,  # and made by our user service
            options={"require": ["exp", "sub", "iss", "aud", "role"]},
        )
    except jwt.PyJWKClientConnectionError:  # we could not read the key list, so we cannot tell
        raise AuthServiceError("The login service is not available right now")
    except jwt.PyJWTError as error:  # a bad signature, a wrong audience, an ended token, a key we do not know
        log.warning("token refused: %s: %s", type(error).__name__, error)  # the real reason goes to our log, not to the caller
        raise NotAuthenticatedError("Invalid or expired token")


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "ADMIN":
        raise ForbiddenError("Admins only")
    return user
