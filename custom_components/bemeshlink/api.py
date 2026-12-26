"""Client of the public, read-only BeMeshLink API (meshinsight/api.py serves it).

Every section comes in an envelope {"generated", "computed_at", "data"}, renewed by each analysis (every 15 to
30 minutes). No key, no account."""
from __future__ import annotations

import asyncio
import re
from typing import Any

import aiohttp

API = "/api/v1"
PAGE = 200              # the most one page may hold
MAX_PAGES = 50
TIMEOUT = aiohttp.ClientTimeout(total=30)
PUBLIC_KEY = re.compile(r"[0-9a-f]{64}")


class BemeshError(Exception):
    """The server did not answer, or not with what was asked."""


class BemeshNotFound(BemeshError):
    """The server does not know this repeater or this section."""


class BemeshRejected(BemeshError):
    """The server refused the parameters; its message says why."""


class BemeshUnexpected(BemeshError):
    """Something answered, but not a BeMeshLink server."""


class BemeshAmbiguous(BemeshError):
    """Several repeaters match."""


class BemeshClient:
    """GET requests on one BeMeshLink server."""

    def __init__(self, session: aiohttp.ClientSession, url: str) -> None:
        self.session, self.url = session, url.rstrip("/")
        self._known: dict[str, tuple[str, Any]] = {}

    async def get(self, path: str, *, cached: bool = False, **params: Any) -> Any:
        """The decoded answer. ``cached``: ask the server whether it changed, and keep the last one."""
        query = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in params.items() if v is not None}
        etag, last = self._known.get(path, (None, None)) if cached else (None, None)
        try:
            async with self.session.get(self.url + path, params=query, timeout=TIMEOUT,
                                        headers={"If-None-Match": etag} if etag else None) as answer:
                if answer.status == 304 and etag:
                    return last
                if answer.status in (400, 404):
                    reason = await self._reason(answer)
                    raise (BemeshNotFound if answer.status == 404 else BemeshRejected)(reason)
                if answer.status != 200:
                    raise BemeshError(f"HTTP {answer.status}")
                try:
                    value = await answer.json()
                except (aiohttp.ContentTypeError, ValueError):
                    value = None
                if not isinstance(value, dict):
                    raise BemeshUnexpected("Unexpected answer")
                if cached and (etag := answer.headers.get("ETag")):
                    self._known[path] = (etag, value)
                return value
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            # the others may quote the address with the position it asks about, and this text goes to the log
            raise BemeshError(str(exc) if isinstance(exc, aiohttp.ClientConnectorError) else type(exc).__name__) from None

    @staticmethod
    async def _reason(answer: aiohttp.ClientResponse) -> str:
        try:
            return str((await answer.json())["error"])
        except (aiohttp.ClientError, ValueError, KeyError, TypeError):
            return f"HTTP {answer.status}"

    async def section(self, name: str, *, cached: bool = False, **params: Any) -> dict[str, Any]:
        """One section of the analysis, with its envelope."""
        envelope = await self.get(f"{API}/{name}", cached=cached, **params)
        if "data" not in envelope:
            raise BemeshUnexpected("Unexpected answer")
        return envelope

    async def data(self, name: str, **params: Any) -> Any:
        return (await self.section(name, **params))["data"]

    async def items(self, name: str, **params: Any) -> list[dict[str, Any]]:
        """Every item of a paged section."""
        out: list[dict[str, Any]] = []
        offset: int | None = 0
        for _ in range(MAX_PAGES):
            page = await self.data(name, limit=PAGE, offset=offset, **params)
            try:
                out += page["items"]
                offset = page["next_offset"]
            except (KeyError, TypeError) as exc:
                raise BemeshUnexpected("Unexpected answer") from exc
            if offset is None:
                break
        return out

    async def find_repeater(self, query: str) -> dict[str, Any]:
        """The only repeater of this name, or whose public key starts so."""
        query = query.strip()
        if PUBLIC_KEY.fullmatch(query.lower()):
            return await self.data(f"nodes/{query.lower()}")
        if not query or len(query) > 256:
            raise BemeshNotFound("Unknown repeater")
        found = (await self.data("nodes", q=query, limit=PAGE))["items"]
        exact = [n for n in found if (n.get("name") or "").casefold() == query.casefold()]
        found = exact or found
        if not found:
            raise BemeshNotFound("Unknown repeater")
        if len(found) > 1:
            raise BemeshAmbiguous(", ".join(f"{n.get('name')} ({n['pk'][:8]})" for n in found[:5]))
        return found[0]
