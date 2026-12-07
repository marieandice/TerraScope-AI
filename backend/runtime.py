"""Resource limits and operational measurements for the local FastAPI service."""

import os
import re
import shutil
import sqlite3
from collections import defaultdict, deque
from contextlib import contextmanager
from hmac import compare_digest
from ipaddress import ip_address
from math import ceil
from secrets import token_urlsafe
from threading import Condition, Lock
from time import monotonic, perf_counter
from urllib.parse import urlsplit

import psutil
import torch
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from starlette.formparsers import MultiPartException

from .config import MAX_UPLOAD_BYTES, PROFILE_PHOTO_MAX_BYTES, ROOT
from .staff_auth import administrator

MIB = 1024 ** 2
router = APIRouter(prefix="/api", tags=["Operations"])


class PreparedImages:
    """An optional short-lived upload cache. The original file is the fallback."""

    def __init__(self, capacity=64 * MIB, lifetime=180):
        self.capacity = capacity
        self.lifetime = lifetime
        self.entries = {}
        self.size = 0

    def discard(self, token):
        entry = self.entries.pop(token, None)
        if entry:
            self.size -= len(entry[1])

    def expire(self, now):
        for token, (expires, _, _, _) in tuple(self.entries.items()):
            if expires <= now:
                self.discard(token)

    def put(self, contents, filename, owner=None):
        now = monotonic()
        self.expire(now)
        if len(contents) > self.capacity:
            return None
        while self.size + len(contents) > self.capacity or len(self.entries) >= 12:
            self.discard(next(iter(self.entries)))
        token = token_urlsafe(24)
        self.entries[token] = (now + self.lifetime, contents, filename, owner)
        self.size += len(contents)
        return token

    def get(self, token, owner=None):
        self.expire(monotonic())
        if token in self.entries:
            _, contents, filename, scope = self.entries[token]
            if scope == owner:
                return contents, filename
        return None


def integer_setting(name, default, minimum, maximum):
    raw = os.getenv(name)
    value = default if raw is None else int(raw)
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}.")
    return value


class InferenceGate:
    def __init__(self):
        self.condition = Condition()
        self.waiting = 0
        self.busy = False

    @contextmanager
    def use(self, *, interactive):
        with self.condition:
            if interactive:
                self.waiting += 1
            try:
                self.condition.wait_for(lambda: not self.busy and (interactive or not self.waiting))
                self.busy = True
            finally:
                if interactive:
                    self.waiting -= 1
        try:
            yield
        finally:
            with self.condition:
                self.busy = False
                self.condition.notify_all()


class RuntimeMetrics:
    def __init__(self):
        self.process = psutil.Process()
        self.process.cpu_percent()
        self.lock = Lock()
        self.values = defaultdict(lambda: deque(maxlen=256))
        self.high_water = 0

    def record(self, name, elapsed, count=1, failed=False):
        with self.lock:
            self.values[name].append((monotonic(), elapsed, count, failed))

    def snapshot(self, device, directory):
        with self.lock:
            memory = self.process.memory_info()
            self.high_water = max(self.high_water, getattr(memory, "peak_wset", memory.rss))
            cpu = self.process.cpu_percent()
            recent = {name: [entry for entry in entries if entry[0] >= monotonic() - 300]
                      for name, entries in self.values.items()}
            peak = self.high_water
        activity = {}
        for name, entries in recent.items():
            if not entries:
                continue
            timings = sorted(entry[1] * 1000 for entry in entries)
            total = sum(entry[2] for entry in entries)
            seconds = sum(entry[1] for entry in entries)
            activity[name] = {"samples": len(entries), "failed": sum(entry[3] for entry in entries),
                              "p50_ms": round(timings[ceil(len(timings) * .50) - 1], 1),
                              "p95_ms": round(timings[ceil(len(timings) * .95) - 1], 1),
                              "units": total, "units_per_processing_second": round(total / seconds, 2) if seconds else None}
        disk = shutil.disk_usage(directory)
        gpu = None
        if device.type == "cuda":
            free, total = torch.cuda.mem_get_info(device)
            try:
                utilization = torch.cuda.utilization(device)
            except (RuntimeError, ImportError, OSError, AttributeError):
                utilization = None
            gpu = {"allocated_bytes": torch.cuda.memory_allocated(device), "reserved_bytes": torch.cuda.memory_reserved(device),
                   "peak_allocated_bytes": torch.cuda.max_memory_allocated(device), "total_bytes": total,
                   "free_bytes": free, "utilization_percent": utilization}
        return {"cpu_process_percent": cpu, "logical_cpus": psutil.cpu_count(), "ram_process_bytes": memory.rss,
                "ram_process_peak_bytes": peak, "ram_system_available_bytes": psutil.virtual_memory().available,
                "disk_free_bytes": disk.free, "disk_total_bytes": disk.total, "gpu": gpu, "activity_last_5_minutes": activity}


class PayloadLimit(MultiPartException):
    pass


class RequestGuard:
    def __init__(self, app):
        self.app = app
        self.token = os.environ.get("TERRASCOPE_API_TOKEN", "")
        self.https_host = None
        self.desktop_host = None
        configured_origin = os.getenv("TERRASCOPE_HTTPS_ORIGIN", "").strip()
        if configured_origin:
            origin = urlsplit(configured_origin)
            if (origin.scheme != "https" or not origin.hostname or origin.username is not None
                    or origin.path or origin.query or origin.fragment or not origin.netloc.isascii()
                    or not re.fullmatch(r"[a-z0-9.\-]+(?::[0-9]{1,5})?", origin.netloc)):
                raise ValueError("Set TERRASCOPE_HTTPS_ORIGIN to the exact HTTPS origin with no path.")
            if re.fullmatch(r"[A-Za-z0-9_-]{32,128}", self.token) is None:
                raise ValueError("Configure a high-entropy proxy token for TERRASCOPE_HTTPS_ORIGIN.")
            self.https_host = origin.netloc.encode("ascii")
            desktop_port = os.getenv("TERRASCOPE_LOCAL_DESKTOP_PORT")
            if desktop_port is not None:
                if not re.fullmatch(r"[1-9][0-9]{0,4}", desktop_port) or int(desktop_port) > 65535:
                    raise ValueError("Set TERRASCOPE_LOCAL_DESKTOP_PORT to a loopback listener port.")
                self.desktop_host = f"127.0.0.1:{desktop_port}".encode("ascii")
        self.heavy_per_minute = integer_setting("TERRASCOPE_HEAVY_REQUESTS_PER_MINUTE", 60, 1, 6000)
        self.recent = deque()
        self.lock = Lock()

    def exceeded(self):
        with self.lock:
            now = monotonic()
            while self.recent and self.recent[0] <= now - 60:
                self.recent.popleft()
            if len(self.recent) >= self.heavy_per_minute:
                return True
            self.recent.append(now)
            return False

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        authorized = self.token and compare_digest(headers.get(b"authorization", b""), b"Bearer " + self.token.encode())
        client = (scope.get("client") or ("",))[0]
        desktop = (self.desktop_host is not None and client == "127.0.0.1" and scope["scheme"] == "http" and
                   headers.get(b"host") == self.desktop_host)
        if self.https_host and not desktop and (
            not authorized or scope["scheme"] != "https" or headers.get(b"host") != self.https_host
        ):
            await JSONResponse({"detail": "Access TerraScope through its configured HTTPS gateway."}, status_code=403)(scope, receive, send)
            return
        if not path.startswith("/api/"):
            await self.app(scope, receive, send)
            return
        try:
            local = ip_address(client).is_loopback
        except ValueError:
            local = client == "testclient"
        if not local and not authorized:
            await JSONResponse({"detail": "TerraScope API access requires local access or a configured API token."}, status_code=403)(scope, receive, send)
            return
        method = scope["method"]
        if method in ("POST", "PUT", "PATCH", "DELETE") and headers.get(b"origin"):
            expected = scope["scheme"].encode() + b"://" + headers.get(b"host", b"")
            if headers[b"origin"] != expected:
                await JSONResponse({"detail": "Submit changes from the TerraScope site."}, status_code=403)(scope, receive, send)
                return
        heavy = method == "POST" and (path.startswith(("/api/predict", "/api/studio/jobs", "/api/studio/export", "/api/studio/offline/")) or path in {"/api/studio/import", "/api/image-preview", "/api/analysis/report"} or path.endswith("/sentinel"))
        if heavy and self.exceeded():
            await JSONResponse({"detail": "Too many analysis or dataset requests. Retry in one minute."}, status_code=429,
                               headers={"Retry-After": "60"})(scope, receive, send)
            return
        if path == "/api/studio/import":
            limit = 2 * 1024 ** 3 + 33 * MIB
        elif path == "/api/studio/offline/imports":
            from .offline_word import MAX_UPLOAD
            limit = MAX_UPLOAD + MIB
        elif path == "/api/studio/areas/import":
            limit = 5 * MIB
        elif path.startswith("/api/predict") or path == "/api/image-preview" or (
            path.startswith("/api/workspace/analyses/") and path.endswith("/original")
        ):
            limit = MAX_UPLOAD_BYTES + MIB
        elif path == "/api/staff/profile/photo":
            limit = PROFILE_PHOTO_MAX_BYTES + 64 * 1024
        elif path == "/api/analysis/report" or path.startswith("/api/workspace/analyses/"):
            limit = 12 * MIB
        else:
            limit = 8 * MIB
        response = JSONResponse({"detail": "The request exceeds the allowed size for this endpoint."}, status_code=413)
        length = headers.get(b"content-length", b"0")
        if not length.isdigit() or len(length) > 18 or int(length) > limit:
            await response(scope, receive, send)
            return

        seen, rejected, status = 0, False, 500
        start = perf_counter()

        async def bounded_receive():
            nonlocal seen, rejected
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                rejected = True
                raise PayloadLimit("Request size limit exceeded.")
            return message

        async def observe(message):
            nonlocal status
            if rejected:
                if message["type"] == "http.response.start":
                    status = 413
                    await response(scope, receive, send)
                return
            if message["type"] == "http.response.start":
                status = message["status"]
                message["headers"] = [*message["headers"], (b"x-content-type-options", b"nosniff")]
            await send(message)

        try:
            await self.app(scope, bounded_receive, observe)
        finally:
            metrics = getattr(scope["app"].state, "runtime_metrics", None)
            if metrics and not path.endswith(("/events", "/system")):
                route = scope.get("route")
                if route:
                    metrics.record(f"{method} {route.path}", perf_counter() - start, failed=status >= 400)


@router.get("/ready")
def readiness(request: Request):
    state = request.app.state
    ready = bool(state.default_model)
    store = getattr(state, "studio_store", None)
    if store:
        try:
            with store.connect() as db:
                db.execute("SELECT 1 FROM studio_settings LIMIT 1").fetchone()
            dataset_ready = True
        except (OSError, sqlite3.Error):
            dataset_ready = False
    else:
        dataset_ready = False
    worker = getattr(state, "studio_worker", None)
    scheduler_ready = bool(worker and worker.thread.is_alive())
    ready = ready and dataset_ready and scheduler_ready
    return JSONResponse({"status": "ready" if ready else "degraded", "inference_ready": bool(state.default_model),
                         "dataset_storage_ready": dataset_ready, "earth_engine_configured": bool(os.getenv("TERRASCOPE_EE_PROJECT")),
                         "scheduler_ready": scheduler_ready,
                         "database_engine": "MySQL" if getattr(getattr(state, "staff_store", None), "mysql", None) else "SQLite"},
                        status_code=200 if ready else 503)


@router.get("/system", dependencies=[Depends(administrator)])
def system(request: Request):
    state = request.app.state
    store = getattr(state, "studio_store", None)
    result = state.runtime_metrics.snapshot(state.device, store.root if store else ROOT)
    if store:
        with store.connect() as db:
            result["jobs"] = dict(db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
            result["active_blocks"] = db.execute("SELECT count(*) FROM blocks WHERE state='working'").fetchone()[0]
            result["pending_blocks"] = db.execute("SELECT count(*) FROM blocks JOIN jobs ON jobs.id=blocks.job WHERE blocks.state='pending' AND jobs.status='running'").fetchone()[0]
    return result
