"""Run browser checks against a temporary TerraScope server and disposable accounts."""

import asyncio
import os
import secrets
import json
from contextlib import contextmanager
from http.cookiejar import CookieJar
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import HTTPCookieProcessor, Request, build_opener, urlopen
from zipfile import ZipFile

import numpy as np
import rasterio
import uvicorn
from PIL import Image
from rasterio.transform import from_origin

from backend.staff_auth import StaffStore
from backend.studio_store import StudioStore, image_fingerprints
from tests.staff_fixture import add_account


@contextmanager
def running_server(port):
    url = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config("backend.main:app", host="127.0.0.1", port=port, access_log=False,
                                          timeout_graceful_shutdown=5))

    def serve():
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as loop:
            loop.run(server.serve())

    runner = Thread(target=serve, daemon=True)
    runner.start()
    try:
        deadline = monotonic() + 90
        while monotonic() < deadline and runner.is_alive():
            try:
                with urlopen(f"{url}/api/ready", timeout=1):
                    break
            except (URLError, TimeoutError):
                sleep(0.25)
        else:
            raise RuntimeError("The isolated TerraScope server did not become ready.")
        yield url
    finally:
        server.should_exit = True
        runner.join(timeout=20)
        if runner.is_alive():
            raise RuntimeError("The isolated TerraScope server did not stop.")


def verify_restarted_workspaces(url, second_password, updated_password):
    for username, password, analysis, place in (
        ("browser-reviewer", updated_password, "Isolation Manila.png", "Manila field notes"),
        ("browser-researcher-b", second_password, "Isolation Cebu.png", "Cebu field notes"),
        ("browser-admin", updated_password, "Isolation Davao.png", "Davao field notes"),
    ):
        client = build_opener(HTTPCookieProcessor(CookieJar()))
        request = Request(url + "/api/staff/login",
                          data=json.dumps({"identifier":username,"password":password}).encode(),
                          headers={"Content-Type":"application/json","X-TerraScope-Auth":"1"})
        with client.open(request, timeout=8) as response:
            assert response.status == 200
        with client.open(url + "/api/workspace/analyses", timeout=8) as response:
            files = {entry["filename"] for entry in json.load(response)["rows"]}
            assert analysis in files and len([name for name in files if name.startswith("Isolation ")]) == 1
        with client.open(url + "/api/workspace/places", timeout=8) as response:
            assert [record["label"] for record in json.load(response)] == [place]
    print("Isolated analysis records and geographic annotations persisted across a server restart.")


def main():
    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="terrascope-browser-tests-") as tmp:
        work = Path(tmp)
        staff = StaffStore(work / "staff.sqlite3")
        _, password = add_account(staff, "browser-reviewer", "Browser test reviewer", "reviewer")
        _, second_password = add_account(staff, "browser-researcher-b", "Browser researcher B", "reviewer")
        _, admin_password = add_account(staff, "browser-admin", "Browser test administrator", "administrator")
        dataset = StudioStore(work / "dataset")
        job = dataset.create_job("Browser fixtures", "import", {})
        for name in ("Cropland", "Forest"):
            image = (root / "frontend" / "assets" / "philippine-patches" / f"{name}.png").read_bytes()
            with dataset.connect(write=True) as db:
                dataset.store_patch(db, job, {"patch_id": f"fixture-{name}", "filename": f"fixture-{name}.png"}, image, image_fingerprints(image))
        archive_path = work / "import-test.zip"
        scene_path = work / "analysis-scene.tif"
        sample = np.array(Image.open(root / "frontend" / "assets" / "philippine-patches" / "Forest.png").convert("RGB"))
        crop = np.array(Image.open(root / "frontend" / "assets" / "philippine-patches" / "Cropland.png").convert("RGB"))
        mask = np.full((128, 128), 255, dtype=np.uint8)
        mask[64:, 64:] = 0
        with rasterio.open(scene_path, "w", driver="GTiff", width=128, height=128, count=3, dtype="uint8",
                           crs="EPSG:32651", transform=from_origin(289000, 1615000, 10, 10)) as scene:
            scene.write(np.concatenate((np.concatenate((crop, sample), axis=1),) * 2, axis=0).transpose(2, 0, 1))
            scene.write_mask(mask)
        with ZipFile(archive_path, "w") as archive:
            archive.writestr("metadata.csv", "patch_id,filename\nfixture-river,fixture-river.png\nmissing,missing.png\n")
            archive.write(root / "frontend" / "assets" / "philippine-patches" / "River.png", "fixture-river.png")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        os.environ.update(TERRASCOPE_AUTH_DB=str(staff.path), TERRASCOPE_DATASET_DIR=str(dataset.root),
                          TERRASCOPE_EE_PROJECT="", TERRASCOPE_AUTH_SECURE_COOKIE="0")
        child_env = {**os.environ, "TERRASCOPE_TEST_URL": url, "TERRASCOPE_TEST_REVIEWER_PASSWORD": password,
                     "TERRASCOPE_TEST_SECOND_RESEARCHER_PASSWORD": second_password,
                     "TERRASCOPE_TEST_UPDATED_PASSWORD": secrets.token_urlsafe(24),
                     "TERRASCOPE_TEST_ADMIN_PASSWORD": admin_password, "TERRASCOPE_TEST_ARCHIVE": str(archive_path),
                     "TERRASCOPE_TEST_SCENE":str(scene_path)}
        with running_server(port):
            subprocess.run(["node", "tests/browser_smoke.cjs"], cwd=root, env=child_env, check=True, timeout=220)
        with running_server(port) as restarted_url:
            verify_restarted_workspaces(restarted_url, second_password, child_env["TERRASCOPE_TEST_UPDATED_PASSWORD"])


if __name__ == "__main__":
    main()
