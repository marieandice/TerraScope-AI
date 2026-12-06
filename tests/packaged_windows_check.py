"""Check the frozen desktop runtime using fresh and separate staff storage."""

import argparse
from base64 import b64decode
import json
import os
from pathlib import Path
import socket
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from starlette.testclient import httpx

from backend.staff_auth import StaffStore
from tests.staff_fixture import add_account, sign_in


def check(bundle, webview, live_imagery):
    with TemporaryDirectory(prefix="terrascope-preview-test-") as temporary:
        root = Path(temporary)
        state = root / "private"
        data = root / "engine-run"
        data.mkdir()
        store = StaffStore(state / "staff/auth.sqlite3")
        admin = add_account(store, "preview-admin", "Preview Administrator", "administrator")
        first = add_account(store, "preview-owner", "Preview Researcher A", "reviewer")
        second = add_account(store, "preview-researcher", "Preview Researcher B", "reviewer")
        environment = {name:value for name,value in os.environ.items() if not name.startswith(("PYTHON", "TERRASCOPE_"))}
        environment["PATH"] = os.pathsep.join((str(Path(os.environ["SystemRoot"]) / "System32"), os.environ["SystemRoot"]))
        if live_imagery:
            environment["TERRASCOPE_EE_PROJECT"] = os.environ["TERRASCOPE_EE_PROJECT"]
        stdio = root / "engine.log"
        with stdio.open("w", encoding="utf-8") as log, socket.socket() as occupied:
            occupied.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            requested = occupied.getsockname()[1]
            command = [str(bundle / "engine/TerraScopeEngine.exe"), "--data-home", str(state), "--run-dir", str(data), "--port", str(requested)]
            with subprocess.Popen(command, cwd=root, env=environment, creationflags=subprocess.CREATE_NO_WINDOW,
                                  stdout=log, stderr=log) as engine:
                try:
                    port = check_server(bundle, engine, data, requested, admin, first, second, live_imagery)
                except Exception:
                    log.flush()
                    print(stdio.read_text(encoding="utf-8",errors="replace")[-9000:], flush=True)
                    raise
                finally:
                    (data / "stop").touch()
                    try: engine.wait(40)
                    except subprocess.TimeoutExpired:
                        engine.kill()
                        engine.wait(10)
                        raise
            assert engine.returncode == 0, engine.returncode
            with socket.socket() as probe:
                assert probe.connect_ex(("127.0.0.1", port)) != 0
        if webview:
            result = root / "webview-result.json"
            run = subprocess.run([str(bundle / "TerraScopeAI.exe"), "--data-home", str(state), "--test-result", str(result)],
                                 env=environment,cwd=root,timeout=125,check=False)
            evidence = json.loads(result.read_text())
            assert run.returncode == 0 and "TerraScope AI" in evidence.get("title", ""), evidence
            with socket.socket() as probe:
                assert probe.connect_ex(("127.0.0.1", evidence["port"])) != 0
            print(f"WebView2 loaded {evidence['title']!r} and released its loopback port.",flush=True)
        assert (state / "datasets/studio.sqlite3").is_file()
        assert not (bundle / "app/staff").exists() and not (bundle / "app/datasets").exists()


def check_server(bundle, engine, folder, requested, admin, first, second, live_imagery):
    ready = folder / "ready.json"
    deadline = monotonic() + 90
    while monotonic() < deadline:
        assert engine.poll() is None, f"Engine exited ({engine.returncode})."
        if ready.exists(): break
        sleep(.2)
    port = json.loads(ready.read_text())["port"]
    assert port != requested, "The engine did not select another port when the preferred port was busy."
    options = {"base_url":f"http://127.0.0.1:{port}", "trust_env":False, "timeout":30}
    with httpx.Client(**options) as guest, httpx.Client(**options) as owner, httpx.Client(**options) as other, httpx.Client(**options) as administrator:
        while monotonic() < deadline:
            assert engine.poll() is None, f"Engine exited ({engine.returncode})."
            try:
                if guest.get("/api/ready",timeout=2).is_success: break
            except httpx.TransportError:
                pass
            sleep(.2)
        else:
            raise TimeoutError("Frozen server did not become ready.")
        assert guest.get("/").is_success
        models = guest.get("/api/health").json()["available_models"]
        assert models == 9, f"Expected nine model options, loaded {models}."
        assert guest.get("/api/workspace/analyses").status_code == 401
        for client, account in ((owner, first), (other, second), (administrator, admin)):
            assert sign_in(client,*account).is_success
        assert administrator.get("/api/staff/researchers").is_success
        assert owner.get("/api/staff/researchers").status_code == 403
        sample = (bundle / "app/frontend/assets/philippine-patches/Forest.png").read_bytes()
        inference = owner.post("/api/predict/auto",files={"file":("Forest.png",sample,"image/png")})
        assert inference.is_success, inference.text[:400]
        analysis = inference.json()
        assert analysis["predicted_class"] == "Forest" and 0 <= analysis["original_confidence"] <= 1
        endpoint = "/api/workspace/analyses/" + analysis["analysis_id"]
        assert owner.put(endpoint,json={"summary":{}}).is_success
        assert other.get(endpoint).status_code == administrator.get(endpoint).status_code == 404
        report = owner.post("/api/analysis/report",json={"id":analysis["analysis_id"]})
        assert report.is_success and report.content.startswith(b"%PDF")
        assert guest.get("/api/metrics").json()["philippines"][0]["test_images"] == 756
        print(f"Frozen engine loaded {models} options. Port fallback, staff scopes, inference and PDF passed. Forest {analysis['original_confidence']:.9f}.",flush=True)
        form = {"model":analysis["model"],"checkpoint_sha256":analysis["checkpoint_sha256"],
                "analysis_id":analysis["analysis_id"],"targets":'[[0,0,"Forest"]]'}
        explanation = owner.post("/api/predict/grad-cam/stream",data=form,files={"file":("Forest.png",sample,"image/png")})
        assert explanation.is_success and json.loads(explanation.text.splitlines()[-1])["event"] == "done", explanation.text[:500]
        assert owner.get(endpoint).json()["assets"]["verified_grad_cam"]["predicted_class"] == "Forest"
        if live_imagery:
            scene = owner.post("/api/imagery/sentinel",json={"latitude":14.5995,"longitude":120.9842,"size":128,
                              "start_date":"2025-02-01","end_date":"2025-04-01"},timeout=145)
            assert scene.is_success, scene.text[:400]
            pixels = b64decode(scene.json()["image_base64"])
            geographic = owner.post("/api/predict/auto",files={"file":("Sentinel.tif",pixels,"image/tiff")})
            assert geographic.is_success, geographic.text[:400]
            result = geographic.json()
            assert result["georeferencing"]["coordinates_available"] and result["patch_count"] > 0
            assert result["imagery_provenance"]["collection"] == scene.json()["provenance"]["collection"]
            print(f"Packaged Earth Engine, GeoTIFF projection and inference passed for {result['patch_count']} valid patches.",flush=True)
    return port


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle",type=Path)
    parser.add_argument("--webview",action="store_true")
    parser.add_argument("--live-imagery",action="store_true",help="Use the environment's authorized TerraScope Earth Engine project.")
    args = parser.parse_args()
    check(args.bundle.resolve(),args.webview,args.live_imagery)
