from fastapi import Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm.exc import StaleDataError

from app.core.errors import AppError


async def handle_app_error(request: Request, exc: AppError):
    body = {"error": {"code": exc.status_code, "message": str(exc)}}
    headers = {}
    if exc.status_code == 401:
        headers["WWW-Authenticate"] = "Bearer"
    if exc.status_code == 503:
        headers["Retry-After"] = "10"  # tell the caller when to come back
    return JSONResponse(status_code=exc.status_code, content=body, headers=headers)


async def handle_changed_at_the_same_moment(request: Request, exc: StaleDataError):
    # Two updates of the same payment came at the same moment, and ours was the second. The caller can try again.
    body = {"error": {"code": 409, "message": "The payment was changed at the same moment. Please try again."}}
    return JSONResponse(status_code=409, content=body)
