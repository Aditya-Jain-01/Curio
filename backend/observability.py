import json
import logging
import math
import re
from base64 import b64encode
from collections import OrderedDict
from contextvars import ContextVar
from http import HTTPStatus
from secrets import compare_digest
from threading import Lock
from time import monotonic
from uuid import uuid4

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse


logger = logging.getLogger("curio.requests")
logger.setLevel(logging.INFO)
logger.addHandler(logging.StreamHandler())
logger.propagate = False
error_logger = logging.getLogger("uvicorn.error")
trace_id: ContextVar[str] = ContextVar("trace_id", default="")
_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_PROBE_PATHS = {"/healthz", "/readyz"}


def problem_response(status: int, detail, headers=None) -> JSONResponse:
    try:
        title = HTTPStatus(status).phrase
    except ValueError:
        title = "HTTP Error"
    return JSONResponse(
        {"title": title, "status": status, "traceid": trace_id.get(), "detail": detail},
        status_code=status, media_type="application/problem+json", headers=headers,
    )


class RequestObservability:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied_id = Headers(scope=scope).get("X-Request-Id", "")
        request_id = supplied_id if _REQUEST_ID.fullmatch(supplied_id) else uuid4().hex
        token = trace_id.set(request_id)
        started_at = monotonic()
        status = 500

        async def send_with_id(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-Id"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            path = getattr(scope.get("route"), "path", None)
            if path is None:
                path = scope["path"] if scope["path"] in _PROBE_PATHS else "<unmatched>"
            logger.info(json.dumps({
                "trace_id": request_id,
                "method": scope["method"],
                "path": path,
                "status": status,
                "latency_ms": round((monotonic() - started_at) * 1000, 2),
            }))
            trace_id.reset(token)


class _RateLimiter:
    def __init__(self, rate, burst):
        if not math.isfinite(rate) or rate < 0 or burst < 1:
            raise ValueError("Rate must be finite and nonnegative and burst must be positive")
        self.rate = rate
        self.burst = burst
        self._buckets = OrderedDict()
        self._lock = Lock()

    def retry_after(self, ip):
        if self.rate == 0:
            return 0
        with self._lock:
            now = monotonic()
            tokens, previous = self._buckets.pop(ip, (self.burst, now))
            tokens = min(self.burst, tokens + (now - previous) * self.rate)
            retry_after = 0 if tokens >= 1 else math.ceil((1 - tokens) / self.rate)
            self._buckets[ip] = (tokens if retry_after else tokens - 1, now)
            if len(self._buckets) > 10_000:
                self._buckets.popitem(last=False)
        return retry_after


class ApiMiddleware:
    def __init__(self, app, *, rate, burst, access_password=None):
        self.app = app
        self.limiter = _RateLimiter(rate, burst)
        self.credentials = b64encode(f"curio:{access_password}".encode()) if access_password else None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] not in _PROBE_PATHS:
            client = scope.get("client")
            retry_after = self.limiter.retry_after(client[0] if client else "")
            if retry_after:
                response = problem_response(429, "Too many requests", {"Retry-After": str(retry_after)})
                await response(scope, receive, send)
                return
            if self.credentials is not None:
                scheme, _, credentials = Headers(scope=scope).get("Authorization", "").partition(" ")
                if scheme.lower() != "basic" or not compare_digest(credentials.encode(), self.credentials):
                    response = problem_response(401, "Authentication required", {
                        "WWW-Authenticate": 'Basic realm="Curio", charset="UTF-8"',
                        "Cache-Control": "no-store",
                    })
                    await response(scope, receive, send)
                    return

        response_started = False

        async def track_response(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, track_response)
        except Exception as error:
            error_logger.error("Request %s failed (%s)", trace_id.get(), type(error).__name__)
            if response_started:
                raise RuntimeError("Request failed after the response started") from None
            await problem_response(500, "An unexpected error occurred")(scope, receive, send)
