from typing import cast

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from konekogate.providers.base import ProviderError

log = structlog.get_logger()


class OpenAIError(Exception):
    def __init__(
        self,
        status: int,
        err_type: str,
        code: str | None,
        message: str,
        param: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status, self.err_type, self.code = status, err_type, code
        self.message, self.param, self.headers = message, param, headers

    def body(self) -> dict[str, dict[str, str | None]]:
        return {
            "error": {
                "message": self.message,
                "type": self.err_type,
                "param": self.param,
                "code": self.code,
            }
        }

    def response(self) -> JSONResponse:
        return JSONResponse(self.body(), status_code=self.status, headers=self.headers)


def bad_request(message: str, code: str | None = None, param: str | None = None) -> OpenAIError:
    return OpenAIError(400, "invalid_request_error", code, message, param)


def unauthorized(
    message: str = "invalid or missing credentials", code: str = "invalid_credentials"
) -> OpenAIError:
    return OpenAIError(401, "authentication_error", code, message)


def forbidden(message: str = "your role does not allow this") -> OpenAIError:
    return OpenAIError(403, "permission_error", "forbidden", message)


def not_found(message: str, code: str = "not_found") -> OpenAIError:
    return OpenAIError(404, "invalid_request_error", code, message)


def conflict(message: str, code: str = "conflict") -> OpenAIError:
    return OpenAIError(409, "invalid_request_error", code, message)


def rate_limited(limit: str, retry_after_ms: int, headers: dict[str, str]) -> OpenAIError:
    seconds = max(1, -(-retry_after_ms // 1000))  # round up
    return OpenAIError(
        429,
        limit,  # OpenAI uses 'requests' or 'tokens' as the type
        "rate_limit_exceeded",
        f"Rate limit reached for {limit} per minute. Try again in {seconds}s.",
        headers={**headers, "retry-after": str(seconds), "retry-after-ms": str(retry_after_ms)},
    )


def upstream_error(e: ProviderError) -> OpenAIError:
    if e.status == 504:
        return OpenAIError(504, "server_error", "upstream_timeout", str(e))
    return OpenAIError(502, "server_error", "upstream_error", str(e))


# Handlers take `Exception`, not the subclass: Starlette's handler type demands it,
# and pyright strict rejects a narrower parameter. cast() is the honest fix.
async def _openai_error(_: Request, exc: Exception) -> JSONResponse:
    return cast(OpenAIError, exc).response()


async def _validation_error(_: Request, exc: Exception) -> JSONResponse:
    errors = cast(RequestValidationError, exc).errors()
    first = errors[0] if errors else {"loc": (), "msg": "invalid request"}
    param = ".".join(str(p) for p in first["loc"] if p != "body") or None
    message = f"{param}: {first['msg']}" if param else str(first["msg"])
    return bad_request(message, code="invalid_request", param=param).response()


async def _http_error(_: Request, exc: Exception) -> JSONResponse:
    e = cast(StarletteHTTPException, exc)
    code = {404: "not_found", 405: "method_not_allowed"}.get(e.status_code)
    return OpenAIError(e.status_code, "invalid_request_error", code, str(e.detail)).response()


async def _unhandled(_: Request, exc: Exception) -> JSONResponse:
    log.error("unhandled_error", exc_info=exc)
    return OpenAIError(500, "server_error", "internal_error", "internal server error").response()


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(OpenAIError, _openai_error)
    app.add_exception_handler(RequestValidationError, _validation_error)  # 422 -> 400
    app.add_exception_handler(StarletteHTTPException, _http_error)  # unknown routes, 405s
    app.add_exception_handler(Exception, _unhandled)  # never leak a traceback
