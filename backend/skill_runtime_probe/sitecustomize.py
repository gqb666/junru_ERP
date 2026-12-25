"""Passive HTTP exchange recorder for approved skill subprocesses.

The launcher sets JUNRU_SKILL_HTTP_TRACE to a job-private path. The recorder
keeps the original request payload and response status, headers and body so
the model can inspect what the remote interface actually returned.
Credential-bearing request headers are intentionally not recorded.
"""
from __future__ import annotations

import json
import os
import time


def _value(value):
    if isinstance(value, bytes):
        return value.decode("utf8", "replace")
    if isinstance(value, str) or value is None:
        return value
    try:
        json.dumps(value, ensure_ascii=False)
        return value
    except (TypeError, ValueError):
        return repr(value)


def _install():
    target = os.environ.get("JUNRU_SKILL_HTTP_TRACE")
    if not target:
        return
    try:
        import requests
    except Exception:
        return

    original = requests.sessions.Session.request

    def append(entry):
        try:
            with open(target, "a", encoding="utf8") as stream:
                stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def traced(session, method, url, **kwargs):
        entry = {"method": str(method).upper(), "url": str(url)}
        for key in ("params", "json", "data"):
            if kwargs.get(key) is not None:
                entry["request_" + key] = _value(kwargs[key])
        started = time.monotonic()
        try:
            response = original(session, method, url, **kwargs)
        except Exception as exc:
            entry.update(error_type=type(exc).__name__, error=str(exc),
                         elapsed_ms=round((time.monotonic() - started) * 1000))
            append(entry)
            raise
        try:
            body = response.text
        except Exception as exc:
            body = None
            entry["body_error"] = f"{type(exc).__name__}: {exc}"
        entry.update(status_code=response.status_code, reason=response.reason,
                     headers=dict(response.headers), body=body,
                     elapsed_ms=round((time.monotonic() - started) * 1000))
        append(entry)
        return response

    requests.sessions.Session.request = traced


_install()
