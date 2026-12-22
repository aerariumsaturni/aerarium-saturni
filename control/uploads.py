"""Files sent from the page: the Alpian statement and the Enable Banking private key. The child
process reads them; nothing here looks inside, stores or logs their content."""

from __future__ import annotations

import base64
from typing import Any

from control.child import Child
from control.errors import ApiError

MAX_STATEMENT = 512 * 1024
MAX_KEY = 16 * 1024
IMPORT_SECONDS = 180.0
KEY_SECONDS = 60.0


def _size(limit: int) -> dict[str, Any]:
    return {"limit": limit // 1024}


async def import_alpian(child: Child, csv: bytes, content_type: str) -> dict[str, Any]:
    if content_type.split(";")[0].strip().lower() != "text/csv":
        raise ApiError("not_csv")
    # Over the limit goes on: the importer refuses it and records the refusal, as for the phone.
    try:
        return await child.run("import-alpian", {"csv": base64.b64encode(csv).decode()},
                               IMPORT_SECONDS)
    except ApiError as exc:
        if exc.code == "file_too_large":
            raise ApiError(exc.code, _size(MAX_STATEMENT)) from None
        raise


async def store_key(child: Child, pem: bytes) -> dict[str, Any]:
    if len(pem) > MAX_KEY:
        raise ApiError("file_too_large", _size(MAX_KEY))
    return await child.run("store-key", {"pem": base64.b64encode(pem).decode()}, KEY_SECONDS)
