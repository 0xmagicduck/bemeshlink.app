"""What is measured, from outside: each check asks one public address of BeMeshLink what a visitor or a device would ask.

A check returns ``{service: Result}``. A service missing from the answer was not measured, which is neither up nor down.
"""
from __future__ import annotations

import base64
import http.client
import json
import os
import socket
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from typing import NamedTuple

OK, DEGRADED, DOWN = 0, 1, 2
SITE, WORKERS, MQTT = "bemeshlink.app", "workers.bemeshlink.app", "mqtt.bemeshlink.app"
TIMEOUT = 10.0             # seconds one network step may take
SLOW = 3000.0              # ms: a visitor notices
QUIET, SILENT = 900.0, 7200.0      # seconds without a packet; the second is the site's own rule (meshinsight/alerts.py)
RETRY_AFTER = 11.0         # longer than ABOUT in meshinsight/support.py: after a failed query it answers from memory for 10 s
CONTROLS = (("one.one.one.one", 443), ("dns.quad9.net", 443))      # do we still have a network ourselves? By name: it takes our DNS too
TLS = ssl.create_default_context()


class Result(NamedTuple):
    state: int
    value: float | None = None      # ms, or seconds of age for AGES
    reason: str | None = None       # a word of words.json, never an exception's text


# In the order of the page. The unit of a service's value: how long it took, or how old what it publishes is.
SERVICES = ("site", "live", "reception", "analysis", "tiles", "api", "mcp", "support", "mqtt", "workers")
AGES = {"reception": SILENT, "analysis": 3600.0}


class Refused(Exception):
    """The service answered, and not what it should."""


def ask(host, path, method="GET", headers=None, body=None, expected=200, limit=65536, read=None):
    """(ms until the answer is in, its first ``limit`` bytes, or what ``read`` makes of the response)."""
    started = time.monotonic()
    connection = http.client.HTTPSConnection(host, timeout=TIMEOUT, context=TLS)
    try:
        connection.request(method, path, body, {"User-Agent": "BeMeshLink-Status/1", **(headers or {})})
        response = connection.getresponse()
        if response.status != expected:
            raise Refused(f"http:{response.status}")
        data = read(response) if read else response.read(limit)
        return (time.monotonic() - started) * 1000, data
    finally:
        connection.close()


def timed(ms):
    return Result(DEGRADED, ms, "slow") if ms > SLOW else Result(OK, ms)


def aged(seconds, late, silent=float("inf")):
    seconds = max(0.0, seconds)
    return Result(DOWN if seconds > silent else DEGRADED if seconds > late else OK, seconds, "late" if seconds > late else None)


def expect(condition):
    if not condition:
        raise Refused("content")


def site():
    ms, body = ask(SITE, "/", limit=16384)
    expect(b"BeMeshLink" in body)
    return {"site": timed(ms)}


def api():
    ms, body = ask(SITE, "/api/v1")
    expect(json.loads(body)["version"] == "v1")
    return {"api": timed(ms)}


def mcp():
    ms, body = ask(SITE, "/api/v1/mcp", "POST", {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"},
                   b'{"jsonrpc":"2.0","id":1,"method":"ping"}')
    expect(json.loads(body)["result"] == {})
    return {"mcp": timed(ms)}


def live():
    """The stream of packets opens with the latest ones: it says both that it runs and when the network was last heard."""
    def hello(response):
        for _ in range(8):
            line = response.readline(1 << 20)
            if line.startswith(b"data:"):
                return line[5:]
        raise Refused("content")
    ms, data = ask(SITE, "/api/v1/live", read=hello)
    heard = [packet["ts"] for packet in json.loads(data)["packets"]]
    return {"live": timed(ms), **({"reception": aged(time.time() - max(heard), QUIET, SILENT)} if heard else {})}


def analysis():
    try:
        _, body = ask(SITE, "/healthz")
    except Refused as error:
        if str(error) != "http:503":        # 503: the report is too old, or cannot be read and then has no age
            raise
        _, body = ask(SITE, "/healthz", expected=503)
    health = json.loads(body)
    return {"analysis": aged(health["analysis_age_seconds"], health["max_analysis_age_seconds"])}


def tiles():
    ms, body = ask(SITE, "/tiles/belgium.pmtiles", headers={"Range": "bytes=0-126"}, expected=206)
    expect(body.startswith(b"PMTiles"))
    return {"tiles": timed(ms)}


def support():
    ms, body = ask(SITE, "/api/v1/support")
    expect("accepting" in json.loads(body))
    return {"support": timed(ms)}


def mqtt():
    """The broker itself accepts the WebSocket: Caddy answers 502 without it."""
    ms, _ = ask(MQTT, "/mqtt", headers={
        "Connection": "Upgrade", "Upgrade": "websocket", "Sec-WebSocket-Version": "13", "Sec-WebSocket-Protocol": "mqtt",
        "Sec-WebSocket-Key": base64.b64encode(os.urandom(16)).decode()}, expected=101, read=lambda response: b"")
    return {"mqtt": timed(ms)}


def workers():
    ms, body = ask(WORKERS, "/api/compute/v1/bootstrap")
    expect(json.loads(body)["origin"] == f"https://{WORKERS}")
    return {"workers": timed(ms)}


# What a check that fails takes down. Without the live stream or /healthz, reception and analysis are not known, not down.
CHECKS = {"site": site, "api": api, "mcp": mcp, "live": live, "analysis": analysis, "tiles": tiles, "support": support,
          "mqtt": mqtt, "workers": workers}


def attempt(name, check):
    try:
        return check()
    except Refused as error:
        reason = str(error)
    except TimeoutError:
        reason = "timeout"
    except (OSError, http.client.HTTPException):
        reason = "connection"
    except (ValueError, KeyError, TypeError, AttributeError):
        reason = "content"
    return {} if name == "analysis" else {name: Result(DOWN, None, reason)}


def online():
    for address in CONTROLS:
        try:
            socket.create_connection(address, timeout=3).close()
            return True
        except OSError:
            pass
    return False


def measure(checks=None, online=online, sleep=time.sleep):
    """One round. A failure is asked again once; if we have no network ourselves, nothing was measured."""
    checks = CHECKS if checks is None else checks
    results = {}
    with ThreadPoolExecutor(len(checks)) as pool:
        def run(names):
            for found in pool.map(lambda name: attempt(name, checks[name]), names):
                results.update(found)
        run(checks)
        failed = [name for name in checks if name in results and results[name].state == DOWN]
        if failed:
            sleep(RETRY_AFTER)
            run(failed)
    if any(result.state == DOWN for result in results.values()) and not online():
        return {}
    return results
