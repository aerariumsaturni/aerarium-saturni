"""`python -m control`: serve the control API on port 8200 of the Compose network."""

from __future__ import annotations

import logging

import uvicorn

from control.app import create_app
from core import overrides
from core.redact import install_secret_filter

PORT = 8200


def config() -> uvicorn.Config:
    return uvicorn.Config(
        create_app(), host="0.0.0.0", port=PORT,
        # The container's own log only: no request lines (they carry query strings).
        log_config=None, access_log=False, server_header=False,
        # `Guard` reads the forwarded headers itself; uvicorn must not rewrite the request.
        proxy_headers=False,
        # `Guard` limits the requests; this only stops a flood of connections (plain text 503).
        # The plain Python loop and parser: lighter than the optional ones.
        loop="asyncio", http="h11", ws="none", lifespan="on",
        limit_concurrency=256, timeout_keep_alive=5, timeout_graceful_shutdown=5)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    install_secret_filter()
    overrides.load_registry()
    overrides.apply()
    uvicorn.Server(config()).run()


if __name__ == "__main__":
    main()
