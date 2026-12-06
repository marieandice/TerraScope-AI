from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
import hashlib
import json
import math
import random
import re
import time

import numpy as np
import requests
from rasterio.crs import CRS
from rasterio.io import MemoryFile
from urllib3.util import Timeout


# Disable Earth Engine's nested retries so there is one retry policy.
ee.data.setMaxRetries(0)
REQUEST_TIMEOUT_S = float(globals().get("REQUEST_TIMEOUT_S", 26))
MAX_REQUEST_ATTEMPTS = int(globals().get("MAX_REQUEST_ATTEMPTS", 2))
if REQUEST_TIMEOUT_S <= 0 or MAX_REQUEST_ATTEMPTS < 1:
    raise ValueError("Request timeout and maximum request attempts must be positive.")
SLOW_STAGE_S = float(globals().get("SLOW_STAGE_S", 8))
VERBOSE_TIMING = bool(globals().get("DIAGNOSTIC_MODE", False)) or (
    str(globals().get("RUN_MODE", "")).strip().lower() in {"diagnostic", "quick", "test"}
)
timing_rows = []


class RequestFailed(RuntimeError):
    """A request failed without a usable result."""


class CandidateTimeout(RequestFailed):
    """The candidate's remaining time cannot fit the next operation."""


class SceneUnavailable(RequestFailed):
    """Earth Engine reported an unavailable individual Sentinel-2 asset."""


def safe_error(error):
    message = re.sub(r"https?://[^\s\"']+", "[URL]", str(error))
    message = re.sub(
        r"(?i)(authorization|access_token|refresh_token|api_key|private_key)\s*[:=]\s*\S+",
        r"\1=[redacted]",
        message,
    )
    return " ".join(message.split())[:500] or type(error).__name__


@contextmanager
def timed(stage, **fields):
    row = {
        **fields,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "stage": stage,
        "status": "ok",
    }
    started = time.monotonic()
    try:
        yield row
    except BaseException as error:
        if isinstance(error, KeyboardInterrupt):
            row["status"] = "interrupted"
        elif isinstance(error, CandidateTimeout):
            row["status"] = "timed_out"
        elif isinstance(error, SceneUnavailable):
            row["status"] = "unavailable"
        else:
            row["status"] = "failed"
        row.setdefault("reason", safe_error(error))
        raise
    finally:
        row["seconds"] = round(time.monotonic() - started, 3)
        timing_rows.append(row)
        if VERBOSE_TIMING or row["seconds"] >= SLOW_STAGE_S or row["status"] in {
            "interrupted", "timed_out", "failed", "unavailable"
        }:
            context = [
                str(row[key]) for key in ("class_name", "site", "candidate_key", "label")
                if row.get(key)
            ]
            suffix = f" | {' / '.join(context)}" if context else ""
            print(f"{stage}: {row['seconds']:.2f}s [{row['status']}]{suffix}", flush=True)


def atomic_bytes(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.stem}-", delete=False) as output:
            temporary = Path(output.name)
            output.write(payload)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def atomic_json(path, value):
    atomic_bytes(path, json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


RUNTIME_CACHE = Path(CACHE_ROOT) / "sentinel_runtime_v1"
RASTER_CACHE = RUNTIME_CACHE / "rasters"
RASTER_CACHE.mkdir(parents=True, exist_ok=True)
project_namespace = hashlib.sha256(str(globals().get("project_id", "default")).encode()).hexdigest()[:16]
invalid_scene_file = RUNTIME_CACHE / f"unavailable_{project_namespace}.json"
try:
    unavailable_scenes = json.loads(invalid_scene_file.read_text(encoding="utf-8"))
    if not isinstance(unavailable_scenes, dict):
        raise ValueError("Expected a dictionary in the unavailable scene cache.")
except (OSError, ValueError):
    unavailable_scenes = {}


def known_bad_scene(scene_id):
    entry = unavailable_scenes.get(scene_id)
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("until"), (int, float))
        and entry["until"] > time.time()
    )


def remember_bad_scene(scene_id, reason):
    unavailable_scenes[scene_id] = {
        "until": time.time() + 24 * 60 * 60,
        "reason": safe_error(reason),
    }
    atomic_json(invalid_scene_file, unavailable_scenes)


def check_deadline(deadline, label="Operation"):
    if deadline is None:
        return REQUEST_TIMEOUT_S
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CandidateTimeout(f"{label}: time limit reached.")
    return remaining


def http_status(error):
    current = error
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        for value in (current, getattr(current, "response", None), getattr(current, "resp", None)):
            status = getattr(value, "status_code", None) or getattr(value, "status", None)
            if isinstance(status, int):
                return status
        current = current.__cause__ or current.__context__
    return None


def scene_asset_error(error, scene_id):
    if not scene_id:
        return False
    message = safe_error(error).lower()
    scene_index = scene_id.rsplit("/", 1)[-1].lower()
    return scene_index in message and (
        "not found" in message or "does not exist" in message
        or "does not have access" in message or "permission denied" in message
    )


def retryable_request(error):
    status = http_status(error)
    message = safe_error(error).lower()
    if status is not None:
        return status in {408, 429, 500, 502, 503, 504} or (
            status == 403 and ("rate limit" in message or "ratelimit" in message)
        )
    if isinstance(error, (TimeoutError, requests.exceptions.Timeout, requests.exceptions.ConnectionError)):
        return True
    return any(hint in message for hint in (
        "computation timed out", "deadline exceeded", "service unavailable",
        "internal error", "temporarily unavailable", "rate limit",
        "too many requests", "connection reset",
    ))


def network_call(label, operation, *, deadline=None, scene_id=None, max_attempts=MAX_REQUEST_ATTEMPTS):
    if scene_id and known_bad_scene(scene_id):
        raise SceneUnavailable(f"Cached unavailable scene: {scene_id}")
    for attempt in range(1, max_attempts + 1):
        timeout = min(REQUEST_TIMEOUT_S, check_deadline(deadline, label))
        try:
            with timed("request_attempt", label=label, scene_id=scene_id, attempt=attempt, timeout_s=round(timeout, 3)):
                result = operation(timeout)
                check_deadline(deadline, label)
            return result
        except (CandidateTimeout, SceneUnavailable):
            raise
        except Exception as error:
            reason = safe_error(error)
            if scene_asset_error(error, scene_id):
                remember_bad_scene(scene_id, reason)
                raise SceneUnavailable(f"{label}: {reason}") from None
            if attempt == max_attempts or not retryable_request(error):
                raise RequestFailed(f"{label} (attempt {attempt}/{max_attempts}): {reason}") from None
            delay = min(4.0, 0.75 * 2 ** (attempt - 1)) + random.uniform(0, 0.25)
            if deadline is not None and check_deadline(deadline, label) <= delay:
                raise CandidateTimeout(f"{label}: time limit reached before retry.") from None
            with timed("retry_backoff", label=label, scene_id=scene_id, attempt=attempt) as row:
                row["status"] = "retry"
                time.sleep(delay)
    raise ValueError("max_attempts must be at least 1")


current_ee_deadline_ms = None


def ee_call(label, operation, *, deadline=None, scene_id=None, max_attempts=MAX_REQUEST_ATTEMPTS):
    def send(timeout):
        global current_ee_deadline_ms
        requested_ms = max(1, int(timeout * 1000))
        if requested_ms != current_ee_deadline_ms:
            ee.data.setDeadline(requested_ms)
            current_ee_deadline_ms = requested_ms
        return operation()
    return network_call(label, send, deadline=deadline, scene_id=scene_id, max_attempts=max_attempts)


def ee_value(computation, label, *, deadline=None, scene_id=None, max_attempts=MAX_REQUEST_ATTEMPTS):
    return ee_call(label, computation.getInfo, deadline=deadline, scene_id=scene_id, max_attempts=max_attempts)
