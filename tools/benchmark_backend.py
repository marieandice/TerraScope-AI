"""Benchmark the running API in an isolated dataset directory and save raw results."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from math import ceil, isqrt
import os
from pathlib import Path
import secrets
from statistics import median
import sys
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter
from unittest.mock import patch

import psutil
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if source := os.getenv("TERRASCOPE_BENCHMARK_SOURCE"):
    sys.path.insert(0, source)
    from backend import config
    config.ROOT = ROOT
    config.FRONTEND = ROOT / "frontend"
    config.MODELS = ROOT / "models"
    config.METRICS = ROOT / "results/model_comparison.csv"
    config.EXPERIMENT_3_METRICS = ROOT / "results/experiment3/experiment3_test_results.csv"
    config.PHILIPPINE_METRICS = ROOT / "results/philippines/final_evaluation.json"
from backend.main import app


def synthetic_block(_worker, block, _options):
    """Drive the real scheduler and file writes without consuming provider quota."""
    import numpy as np

    size = block["size"]
    seed = [block["epsg"], block["left"], block["top"]]
    rng = np.random.default_rng(seed)
    rgb = rng.integers(0, 255, (3, size, size), dtype=np.uint8)
    valid = np.ones((size, size), dtype=bool)
    return rgb, valid, {"system:index":"TerraScope synthetic benchmark", "system:time_start":1741600000000}


def sign_in_local_benchmark(client, directory):
    # Previous snapshots have no staff endpoints.
    try:
        from backend.staff_api import NewAccount
        from backend.staff_auth import HASHER, StaffStore
    except ModuleNotFoundError as error:
        if error.name in {"backend.staff_api", "backend.staff_auth"}:
            return
        raise
    store = getattr(app.state, "staff_store", None) or StaffStore(Path(directory) / "isolated-staff.sqlite3")
    app.state.staff_store = store
    password = secrets.token_urlsafe(24)
    fields = NewAccount(username="benchmark-admin", email="benchmark@example.test", full_name="Benchmark",
                        role="administrator", password=password)
    with store.connect(write=True) as db:
        store.create_account(db, fields, HASHER.hash(password))
    response = client.post("/api/staff/login", headers={"X-TerraScope-Auth":"1"},
                           json={"identifier":fields.username, "role":fields.role, "password":password})
    response.raise_for_status()
    client.headers["X-TerraScope-CSRF"] = response.json()["csrf"]


def timed(request, timings):
    start = perf_counter()
    response = request()
    timings.append(round((perf_counter() - start) * 1000, 2))
    response.raise_for_status()
    return response


def latency(values):
    return {"samples": len(values), "median_ms": median(values), "max_ms": max(values)} if values else None


def metadata_scale(client, sizes):
    """Measure indexed, synthetic metadata queries independently of Earth Engine and file I/O."""
    from backend.studio_store import ORIGINAL_CLASSES, REMAP, now

    process = psutil.Process()
    store = app.state.studio_store
    job = store.create_job("Synthetic metadata benchmark", "import", {"requested": max(sizes)})
    previous = 0
    for size in sizes:
        with store.connect(write=True) as db:
            rows = []
            for index in range(previous, size):
                label = ORIGINAL_CLASSES[index % len(ORIGINAL_CLASSES)]
                patch = f"BENCH_{index:06}"
                lat, lon = 14 + (index // 400) * .001, 120 + (index % 400) * .001
                signature = f"{index:064x}"
                rows.append((patch, job, patch + ".png", "synthetic", signature, signature, f"{index:016x}",
                             9000, lat, lon, now(), json.dumps({"seed_area": f"Bench {index % 12}", "quality_score": .8}),
                             label, label, REMAP[label], "Accepted", "Benchmark"))
            db.executemany("""INSERT INTO patches(patch_id,job,filename,path,file_sha256,pixel_sha256,perceptual_hash,
                byte_count,latitude,longitude,created,metadata,candidate_label)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""", (row[:13] for row in rows))
            db.executemany("""INSERT INTO single_label_annotations
                (patch_id,human_verified_label,remapped_landcover_label,review_status,reviewer)
                VALUES(?,?,?,?,?)""", ((row[0],*row[13:]) for row in rows))
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (job,))
        previous = size
        result = {}
        probes = {"overview": "/api/studio/overview", "deep_filtered_page": f"/api/studio/patches?status=Accepted&collection={job}&page={max(1, size // 48)}",
                  "coverage": "/api/studio/coverage?west=119.99&east=120.5&south=13.99&north=14.5&zoom=10"}
        for label, route in probes.items():
            timings = []
            for _ in range(4):
                response = timed(lambda: client.get(route), timings).json()
            result[label] = latency(timings[1:])
            if label == "overview":
                assert response["totals"]["stored"] == size
            elif label == "coverage":
                assert response["total"] == size
            else:
                assert len(response["rows"]) <= 24 and response["count"] == size
        result["database_mib"] = round(store.db.stat().st_size / 2**20, 2)
        result["working_set_mib"] = round(process.memory_info().rss / 2**20, 1)
        yield f"synthetic_{size}", result


def prediction(client, name, contents, path, timings):
    result = timed(lambda: client.post(path, files={"file": (name, contents, "image/png")}), timings).json()
    return {key: value for key, value in result.items() if key not in {"timestamp", "inference_ms"}}


def benchmarks(client, sizes, deadline, concurrency):
    import io
    from PIL import Image

    health, inference = [], []
    sample = ROOT / "frontend/assets/philippine-patches/River.png"
    raster = Image.open(sample).convert("RGB")
    output = io.BytesIO()
    tiled = Image.new("RGB", (128, 128))
    for index, file in enumerate(sorted(sample.parent.glob("*.png"))[:4]):
        tiled.paste(Image.open(file).convert("RGB"), (index % 2 * 64, index // 2 * 64))
    tiled.save(output, format="PNG")
    single = io.BytesIO()
    raster.save(single, format="PNG")
    cases = []
    for file in sorted(sample.parent.glob("*.png")):
        cases.append(prediction(client, file.name, file.read_bytes(), "/api/predict/auto", inference))
    cases.append(prediction(client, "four.png", output.getvalue(), "/api/predict/auto", inference))
    for _ in range(12):
        timed(lambda: client.get("/api/health"), health)
    yield "inference", {"cases": cases, "latency": latency(inference), "health_latency": latency(health)}

    process = psutil.Process()
    for size in sizes:
        # Each size uses a fresh store so exact duplicate rejection cannot bias its yield.
        from backend.studio_store import StudioStore
        with TemporaryDirectory(prefix=f"terrascope-{size}-") as directory:
            original = app.state.studio_store
            original_worker = getattr(app.state, "studio_worker", None)
            from backend.studio_jobs import StudioWorker
            worker = StudioWorker(StudioStore(directory), app.state)
            app.state.studio_store = worker.store
            worker.start()
            app.state.studio_worker = worker
            try:
                width = min(64, isqrt(size - 1) + 1)
                areas = [{"geometry":{"type":"Point", "coordinates":[120.95, 14.62 + .65 * index]}}
                         for index in range(ceil(size / (width * width)))]
                options = {"name": f"Benchmark {size}", "areas": areas,
                           "rows": width, "columns": width, "max_patches": size, "start_date": "2025-01-01", "end_date": "2025-03-31",
                           "concurrency": concurrency, "candidate_label": "Residential"}
                timings, health, inference = [], [], []
                plan = timed(lambda: client.post("/api/studio/plan?grid=false", json=options), timings).json()
                job = timed(lambda: client.post("/api/studio/jobs", json=options), timings).json()["id"]
                start = perf_counter()
                rss, cpu = [], []
                process.cpu_percent()
                sleeper = Event()
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(prediction, client, sample.name, single.getvalue(), "/api/predict/auto", inference)
                    while True:
                        result = timed(lambda: client.get(f"/api/studio/jobs/{job}"), health).json()
                        rss.append(process.memory_info().rss)
                        cpu.append(process.cpu_percent())
                        elapsed = perf_counter() - start
                        if result["status"] != "running" or elapsed >= deadline:
                            break
                        if len(health) % 45 == 0:
                            print(f"{size} patches: {result['downloaded']} downloaded after {elapsed:.0f} s", flush=True)
                        if pending.done() and len(health) % 5 == 0:
                            pending.result()
                            pending = pool.submit(prediction, client, sample.name, single.getvalue(), "/api/predict/auto", inference)
                        sleeper.wait(1)
                    pending.result()
                system = client.get("/api/system")
                yield str(size), {"grid_preview": {key: plan[key] for key in ("patches", "blocks")}, "preview_ms": timings[0],
                                  "download_concurrency": concurrency,
                                  "queue_ms": timings[1], "seconds": round(elapsed, 2), "job_status": result["status"],
                                  "counts": result["counts"], "downloaded_patches": result["downloaded"],
                                  "downloaded_patches_per_second": round(result["downloaded"] / max(elapsed, .001), 2),
                                  "errors": result["errors"], "peak_sampled_rss_mib": round(max(rss) / 2**20, 1),
                                  "peak_sampled_process_cpu_pct": max(cpu), "job_status_latency": latency(health),
                                  "runtime": system.json() if system.is_success else None,
                                  "interactive_inference_latency": latency(inference)}
                if result["counts"]["accepted"] == 0 or result["status"] == "running":
                    break
            finally:
                worker.stop()
                app.state.studio_store = original
                app.state.studio_worker = original_worker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sizes", nargs="*", type=int, default=[])
    parser.add_argument("--metadata-sizes", nargs="*", type=int, default=[])
    parser.add_argument("--metadata-only", action="store_true")
    parser.add_argument("--simulate-provider", action="store_true", help="Use synthetic imagery with the real collection scheduler and files.")
    parser.add_argument("--seconds-per-job", type=int, default=180)
    parser.add_argument("--collection-concurrency", type=int, choices=range(1, 5), default=2)
    args = parser.parse_args()
    if any(not 1 <= size <= 10000 for size in args.sizes):
        parser.error("Collection benchmarks support 1–10000 patches per job.")
    if args.sizes and not args.simulate_provider and not os.environ.get("TERRASCOPE_EE_PROJECT"):
        parser.error("Set TERRASCOPE_EE_PROJECT for live Earth Engine collection.")
    with TemporaryDirectory(prefix="terrascope-benchmark-") as directory:
        os.environ["TERRASCOPE_DATASET_DIR"] = directory
        os.environ["TERRASCOPE_AUTH_DB"] = str(Path(directory) / "isolated-staff.sqlite3")
        if args.metadata_only:
            from backend.studio_store import StudioStore
            app.state.studio_store = StudioStore(directory)
            results = {}
            client = TestClient(app)
            sign_in_local_benchmark(client, directory)
            for key, result in metadata_scale(client, sorted(set(args.metadata_sizes or [10000, 27000, 50000, 100000]))):
                results[key] = result
                args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
                print(key, result, flush=True)
            return
        start = perf_counter()
        from contextlib import nullcontext
        provider = patch("backend.studio_jobs.StudioWorker.read_block", synthetic_block) if args.simulate_provider else nullcontext()
        with provider, TestClient(app) as client:
            sign_in_local_benchmark(client, directory)
            results = {"startup_seconds": round(perf_counter() - start, 2), "health": client.get("/api/health").json(),
                       "provider": "synthetic" if args.simulate_provider else "Earth Engine"}
            for key, result in benchmarks(client, args.sizes, args.seconds_per_job, args.collection_concurrency):
                results[key] = result
                args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
                print(key, {k: v for k, v in result.items() if k not in {"cases", "errors", "runtime"}}, flush=True)
            for key, result in metadata_scale(client, sorted(set(args.metadata_sizes))) if args.metadata_sizes else ():
                results[key] = result
                args.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
                print(key, result, flush=True)


if __name__ == "__main__":
    main()
