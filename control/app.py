"""The HTTP side of the control service.

`Guard` wraps the whole application and applies the same rules to every route, those added later
included, before any route code runs:

1. the host the browser used must be ours (stops a page that rebinds its own name to us);
2. a request that is not a GET must carry an `Origin` equal to that host;
3. only `OPEN_ROUTES` answer without a session;
4. a body is read in full, within a limit, and the session is checked again after it.

`web` is the expected caller, but any container on the Compose network can connect. The only thing
taken on trust is X-Forwarded-Host and X-Forwarded-Proto: they describe the browser's request.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from control import connectors, jobs, language, overview, remote, settings_api, uploads
from control.auth import SESSION_SECONDS, Auth, AuthError
from control.banks_api import MAX_NAME, Banks, country_code
from control.child import Child
from control.errors import ApiError
from control.hosts import DEFAULT_PORT, host_allowed, parse_host, parse_origin
from core import overrides, settings
from core.i18n import t

log = logging.getLogger("control")

COOKIE = "aerarium_session"
MAX_BODY = 1024 * 1024
MAX_OPEN_BODY = 16 * 1024          # without a login: a password, a code, an address
BODY_SECONDS = 30.0
STATUS_SECONDS = 90.0              # the checkup: a database that answers slowly, a few checks
MIGRATE_SECONDS = 600.0            # a migration may rewrite a large table
PURGE_SECONDS = 24 * 3600.0         # old statements are looked for at the start and once a day
MAX_REQUESTS = 64                  # at once; more get 503
# (method, path) that answer without a session. Everything else, unknown paths included, needs one.
# `/logout` is here so that an expired session can still clear its cookie.
OPEN_ROUTES = frozenset({("GET", "/health"), ("GET", "/state"),
                         ("POST", "/setup"), ("POST", "/login"), ("POST", "/logout"),
                         # the `state` in the address is what authorises this one
                         ("POST", "/banks/complete")})


def problem(status: int, code: str, params: dict[str, Any] | None = None,
            **extra: Any) -> JSONResponse:
    """`{"error": code, "message": text}` in the user's language, plus `extra`."""
    text = t(f"control.error.{code}", language(), seconds=extra.get("retry_after", ""),
             **(params or {}))
    body = {"error": code, "message": text, **extra}
    response = JSONResponse(body, status_code=status)
    if "retry_after" in extra:
        response.headers["Retry-After"] = str(extra["retry_after"])
    return response


# ---------------------------------------------------------------------------- where from

class Rejected(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


def _header(scope: dict, name: bytes) -> str | None:
    """A header that may appear only once; repeated, it is refused."""
    values = [v for k, v in scope["headers"] if k == name]
    if len(values) > 1:
        raise Rejected(403, "forbidden_host")
    return values[0].decode("latin-1") if values else None


def forwarded_scheme(scope: dict) -> str:
    scheme = (_header(scope, b"x-forwarded-proto") or "http").lower()
    if scheme not in DEFAULT_PORT:
        raise Rejected(403, "forbidden_host")
    return scheme


def dashboard_protected() -> bool:
    """The switch that asks the password for the whole dashboard. A value that cannot be read
    counts as on: the web app must then ask, not open."""
    try:
        return bool(settings.get("DASHBOARD_LOGIN_REQUIRED"))
    except ValueError:
        return True


def _base_url() -> str:
    try:
        return settings.get("APP_BASE_URL") or ""
    except ValueError:
        return ""


def check_source(scope: dict) -> str:
    """Rules 1 and 2. Raises `Rejected`; returns the name of the host."""
    scheme = forwarded_scheme(scope)
    # Without X-Forwarded-Host (the health check, a direct call) the plain Host counts.
    given = _header(scope, b"x-forwarded-host")
    host = parse_host((_header(scope, b"host") if given is None else given) or "", scheme)
    if host is None or not host_allowed(host[0], _base_url()):
        raise Rejected(403, "forbidden_host")
    if scope["method"] != "GET":
        origin = parse_origin(_header(scope, b"origin") or "")
        if origin is None or origin != host:
            raise Rejected(403, "forbidden_origin")
    return host[0]


def session_token(scope: dict) -> str | None:
    """Our cookie. Split by hand: `SimpleCookie` gives up at the first cookie it does not like,
    and on localhost the browser also sends the cookies of every other local application."""
    for name, value in scope["headers"]:
        if name == b"cookie":
            for pair in value.decode("latin-1").split(";"):
                key, _, token = pair.strip().partition("=")
                if key == COOKIE:
                    return token
    return None


# ------------------------------------------------------------------------------- the guard

class Guard:
    def __init__(self, app: Callable, auth: Auth, pool: ThreadPoolExecutor):
        self.app, self.auth, self._pool = app, auth, pool
        self._running = 0

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return None                      # no websockets here: uvicorn refuses them too
        started = False

        async def private_send(message: dict) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                message = {**message, "headers": [
                    *message.get("headers", []), (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff")]}
            await send(message)

        # The health check always gets in: a busy service is not a broken one.
        if self._running >= MAX_REQUESTS and scope["path"] != "/health":
            await problem(503, "busy")(scope, receive, private_send)
            return None
        self._running += 1
        try:
            receive = await self._admit(scope, receive)
            await self.app(scope, receive, private_send)
        except Rejected as refused:
            await problem(refused.status, refused.code)(scope, receive, private_send)
        except Exception as exc:  # noqa: BLE001 - its text could hold what the user typed
            _log_failure(exc)
            if not started:
                await problem(500, "internal")(scope, receive, private_send)
        finally:
            self._running -= 1

    async def _admit(self, scope: dict, receive: Callable) -> Callable:
        # Off the loop: `apply()` waits for its lock while another request is saving.
        await asyncio.get_running_loop().run_in_executor(self._pool, overrides.apply)
        check_source(scope)
        is_open = (scope["method"], scope["path"]) in OPEN_ROUTES
        if not is_open and not self.auth.is_open(session_token(scope)):
            raise Rejected(401, "login_required")
        limit = MAX_OPEN_BODY if is_open else _body_limit(scope)
        length = _header(scope, b"content-length")
        if length is not None and (not length.isdecimal() or int(length) > limit):
            raise Rejected(413, "too_large")
        if scope["method"] == "GET":
            return receive
        replay = await _read_body(receive, limit)
        # The body may have taken a while: the password can have been reset in the meantime.
        if not is_open and not self.auth.is_open(session_token(scope)):
            raise Rejected(401, "login_required")
        return replay


def _body_limit(scope: dict) -> int:
    """A statement is larger than anything else the page sends."""
    if scope["method"] == "POST" and scope["path"].startswith("/uploads/statement/"):
        return jobs.MAX_UPLOAD
    return MAX_BODY


async def _read_body(receive: Callable, limit: int) -> Callable:
    """Read the body now, within `limit` and a time; returns a `receive` that replays it."""
    body = bytearray()
    try:
        async with asyncio.timeout(BODY_SECONDS):
            more = True
            while more:
                message = await receive()
                if message["type"] == "http.disconnect":
                    raise Rejected(400, "bad_request")
                body += message.get("body", b"")
                more = message.get("more_body", False)
                if len(body) > limit:
                    raise Rejected(413, "too_large")
    except TimeoutError:
        raise Rejected(408, "bad_request") from None
    replayed = False

    async def replay() -> dict:
        nonlocal replayed
        if replayed:
            return await receive()
        replayed = True
        return {"type": "http.request", "body": bytes(body), "more_body": False}

    return replay


def _log_failure(exc: BaseException) -> None:
    """Class and place only: an exception's text can quote a value."""
    frame = exc.__traceback__
    while frame is not None and frame.tb_next is not None:
        frame = frame.tb_next
    where = f"{frame.tb_frame.f_code.co_filename}:{frame.tb_lineno}" if frame else "?"
    log.error("unexpected %s at %s", type(exc).__name__, where)


# ------------------------------------------------------------------------------ the routes

async def json_body(request: Request) -> Any:
    try:
        data = json.loads(await request.body())
        json.dumps(data, ensure_ascii=False).encode("utf-8")    # refuses lone surrogates
    except (ValueError, RecursionError):
        raise Rejected(400, "bad_request") from None
    return data


async def _text_fields(request: Request, *names: str) -> list[str]:
    data = await json_body(request)
    if not isinstance(data, dict) or not all(isinstance(data.get(n), str) for n in names):
        raise Rejected(400, "bad_request")
    return [data[n] for n in names]


def create_app(auth: Auth | None = None, child: Child | None = None,
               clock: Callable[[], float] = time.monotonic) -> Guard:
    auth = auth or Auth()
    child = child or Child()
    banks = Banks(child, clock)
    # Few threads: this runs next to everything else on a 1 GB machine.
    pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="control")

    # Its own threads: a database that does not answer must not hold up the login or `Guard`.
    database_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="database")

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        auth.refresh()                       # prints the setup code
        with contextlib.suppress(OSError):   # `remote.watch` tries again, and says so
            await off_loop(remote.expire_key, True)
        watchers = [asyncio.create_task(auth.watch()), asyncio.create_task(remote.watch(off_loop)),
                    asyncio.create_task(purge_daily())]
        try:
            yield
        finally:
            for watcher in watchers:
                watcher.cancel()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False,
                  lifespan=lifespan)

    async def off_loop(function: Callable, *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(pool, function, *args)

    async def purge_daily() -> None:
        while True:
            with contextlib.suppress(Exception):       # the next day tries again
                await off_loop(jobs.purge_statements)
            await asyncio.sleep(PURGE_SECONDS)

    def still_signed_in(request: Request) -> Callable[[], None]:
        token = session_token(request.scope)

        def check() -> None:
            if not auth.is_open(token):
                raise Rejected(401, "login_required")
        return check

    async def in_database(function: Callable, *args: Any) -> Any:
        return await asyncio.get_running_loop().run_in_executor(database_pool, function, *args)

    @app.exception_handler(ApiError)
    async def not_done(_: Request, exc: ApiError) -> JSONResponse:
        return problem(exc.status, exc.code, exc.params, **exc.extra)

    @app.exception_handler(Rejected)
    async def rejected(_: Request, exc: Rejected) -> JSONResponse:
        return problem(exc.status, exc.code)

    @app.exception_handler(AuthError)
    async def refused(_: Request, exc: AuthError) -> JSONResponse:
        extra = {} if exc.retry_after is None else {"retry_after": exc.retry_after}
        return problem(exc.status, exc.code, **extra)

    @app.exception_handler(HTTPException)
    async def no_route(_: Request, exc: HTTPException) -> JSONResponse:
        return problem(exc.status_code, "not_found" if exc.status_code == 404 else "bad_request")

    @app.exception_handler(RequestValidationError)     # FastAPI's own answer quotes the input
    @app.exception_handler(settings_api.InvalidRequest)
    async def bad_shape(_: Request, exc: Exception) -> JSONResponse:
        return problem(400, "bad_request")

    @app.exception_handler(settings_api.InvalidSettings)
    async def bad_values(_: Request, exc: settings_api.InvalidSettings) -> JSONResponse:
        return problem(422, "invalid_settings", fields=exc.fields)

    @app.exception_handler(settings_api.SaveFailed)
    async def not_saved(_: Request, exc: settings_api.SaveFailed) -> JSONResponse:
        return problem(exc.status, exc.code)

    @app.exception_handler(Exception)
    async def broken(_: Request, exc: Exception) -> JSONResponse:
        return problem(500, "internal")      # Starlette raises it again and `Guard` logs it

    async def state(authenticated: bool) -> dict[str, Any]:
        admin = auth.refresh()
        answer = {"configured": admin.state != "absent", "unreadable": admin.state == "unreadable",
                  "authenticated": authenticated, "language": language(),
                  "dashboard_protected": dashboard_protected()}
        if authenticated:
            answer["settings_unreadable"] = await off_loop(settings_api.file_unreadable)
        return answer

    async def signed_in(request: Request, token: str) -> JSONResponse:
        response = JSONResponse(await state(True))
        response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, path="/", httponly=True,
                            samesite="strict", secure=forwarded_scheme(request.scope) == "https")
        return response

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/state")
    async def get_state(request: Request) -> dict[str, Any]:
        return await state(auth.is_open(session_token(request.scope)))

    @app.post("/setup")
    async def setup(request: Request) -> JSONResponse:
        code, password = await _text_fields(request, "code", "password")
        return await signed_in(request, await auth.setup(code, password))

    @app.post("/login")
    async def login(request: Request) -> JSONResponse:
        (password,) = await _text_fields(request, "password")
        return await signed_in(request, await auth.login(password))

    @app.post("/logout")
    async def logout(request: Request) -> JSONResponse:
        auth.close_session(session_token(request.scope))
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict",
                               secure=forwarded_scheme(request.scope) == "https")
        return response

    @app.get("/settings")
    async def get_settings(group: str | None = None) -> list[dict[str, Any]]:
        return await off_loop(settings_api.list_settings, group)

    @app.put("/settings")
    async def put_settings(request: Request, group: str | None = None) -> list[dict[str, Any]]:
        await off_loop(settings_api.change_settings, await json_body(request),
                       check_source(request.scope), still_signed_in(request))
        return await off_loop(settings_api.list_settings, group)

    # -- connectors

    @app.get("/connectors")
    async def get_connectors() -> list[dict[str, Any]]:
        return await in_database(connectors.list_connectors)

    @app.post("/connectors/{row_id}/enabled")
    async def switch(request: Request, row_id: str) -> dict[str, Any]:
        body = await json_body(request)
        enabled = body.get("enabled") if isinstance(body, dict) else None
        if not isinstance(enabled, bool):
            raise Rejected(400, "bad_request")
        await off_loop(connectors.set_enabled, row_id, enabled, still_signed_in(request))
        return {"id": row_id, "enabled": enabled}

    @app.post("/connectors/{row_id}/update")
    async def update(row_id: str) -> JSONResponse:
        return JSONResponse({"request_id": await in_database(connectors.request_update, row_id)},
                            status_code=202)

    @app.post("/connectors/{row_id}/closed")
    async def close_accounts(request: Request, row_id: str) -> dict[str, Any]:
        body = await json_body(request)
        accounts = body.get("accounts") if isinstance(body, dict) else None
        if not isinstance(accounts, list) or not all(type(a) is int for a in accounts):
            raise Rejected(400, "bad_request")
        await in_database(connectors.close_accounts, row_id, accounts)
        return {"id": row_id, "closed": accounts}

    @app.get("/requests/{request_id}")
    async def get_request(request_id: str) -> dict[str, Any]:
        found = await in_database(connectors.request_outcome, request_id)
        if found is None:
            raise Rejected(404, "not_found")
        return found

    # -- banks

    @app.get("/banks")
    async def get_banks(country: str = "", q: str = "") -> list[dict[str, str]]:
        code = country_code(country)
        connectors.need_keys(connectors.BANKS)
        return await banks.search(code, q)

    @app.post("/banks/start")
    async def start_bank(request: Request) -> dict[str, Any]:
        """`country` may be left out for a bank already connected."""
        body = await json_body(request)
        if not isinstance(body, dict):
            raise Rejected(400, "bad_request")
        bank, country = body.get("bank"), body.get("country") or ""
        if (not isinstance(bank, str) or not isinstance(country, str) or not bank.strip()
                or len(bank) > MAX_NAME or not bank.isprintable()):
            raise Rejected(400, "bad_request")
        country = country_code(country or await off_loop(connectors.country_of, bank))
        connectors.need_keys(connectors.BANKS)
        await in_database(connectors.check_database)      # or the approval would be for nothing
        return await banks.start(bank.strip(), country, auth.refresh().generation)

    @app.post("/banks/complete")
    async def complete_bank(request: Request) -> dict[str, Any]:
        (url,) = await _text_fields(request, "url")
        done = await banks.complete(url, lambda: auth.refresh().generation)
        await off_loop(connectors.switch_on_connected, done["bank"])
        return done

    # -- jobs of the page, schedule, backups, status

    @app.get("/schedule")
    async def get_schedule() -> dict[str, Any]:
        return await in_database(overview.list_schedule)

    @app.get("/backups")
    async def get_backups() -> dict[str, Any]:
        return await in_database(overview.list_backups)

    @app.get("/status")
    async def get_status() -> dict[str, Any]:
        return await child.run("status", {}, STATUS_SECONDS)

    @app.post("/jobs/migrate")
    async def migrate_database() -> dict[str, Any]:
        """Not a request for the scheduler: it must work before `job_requests` exists."""
        body = await child.run("migrate", {}, MIGRATE_SECONDS)
        return body

    @app.post("/jobs/{name}")
    async def ask_job(request: Request, name: str) -> JSONResponse:
        body = await json_body(request)
        request_id = await in_database(jobs.ask, name, body)
        return JSONResponse({"request_id": request_id}, status_code=202)

    @app.post("/uploads/statement/{provider}")
    async def upload_statement(request: Request, provider: str) -> JSONResponse:
        done = await off_loop(jobs.import_statement, provider, request.headers.get("content-type", ""),
                              await request.body())
        return JSONResponse(done, status_code=202)

    # -- files

    @app.post("/uploads/alpian")
    async def upload_alpian(request: Request) -> dict[str, Any]:
        connectors.need_on(connectors.ALPIAN)
        return await uploads.import_alpian(child, await request.body(),
                                           request.headers.get("content-type", ""))

    @app.post("/uploads/enablebanking-key")
    async def upload_key(request: Request) -> dict[str, Any]:
        return await uploads.store_key(child, await request.body())

    # -- remote access

    @app.get("/remote")
    async def get_remote(request: Request) -> dict[str, Any]:
        return await off_loop(remote.view, check_source(request.scope))

    @app.put("/remote")
    async def put_remote(request: Request) -> dict[str, Any]:
        body = await json_body(request)
        if (not isinstance(body, dict) or set(body) - {"on", "name", "auth_key"}
                or not isinstance(body.get("on"), bool)
                or not all(isinstance(body[k], str) for k in ("name", "auth_key") if k in body)
                or not body["on"] and len(body) > 1):
            raise Rejected(400, "bad_request")
        host = check_source(request.scope)
        await off_loop(remote.change, body["on"], body.get("name"), body.get("auth_key"), host,
                       still_signed_in(request))
        return await off_loop(remote.view, host)

    @app.post("/remote/logout")
    async def leave_tailnet(request: Request) -> dict[str, Any]:
        host = check_source(request.scope)
        await off_loop(remote.logout, host, still_signed_in(request))
        return await off_loop(remote.view, host)

    return Guard(app, auth, pool)
