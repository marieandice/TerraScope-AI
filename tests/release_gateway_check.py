"""Rehearse an allowlisted TerraScope stage behind Caddy on Windows loopback."""

import argparse
import io
import json
import os
import secrets
import socket
import ssl
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
import numpy as np
from PIL import Image
from starlette.testclient import httpx

from backend.staff_auth import StaffStore
from tests.staff_fixture import add_account, sign_in
from tools.stage_release import verify


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def certificates(directory):
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TerraScope disposable test CA")])
    now = datetime.now(timezone.utc)
    ca = (x509.CertificateBuilder().subject_name(issuer).issuer_name(issuer).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
          .not_valid_after(now + timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, None, None), critical=True)
          .sign(ca_key, hashes.SHA256()))
    certificate = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(minutes=1))
                   .not_valid_after(now + timedelta(days=1))
                   .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
                   .sign(ca_key, hashes.SHA256()))
    certificate_path = directory / "test.crt"
    trust_path = directory / "test-ca.crt"
    key_path = directory / "test.key"
    trust_path.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    certificate_path.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()))
    return certificate_path, key_path, trust_path


def wait_for_gateway(guest, processes):
    for _ in range(75):
        assert all(process.poll() is None for process in processes), "Gateway or backend exited before readiness."
        try:
            if guest.get("/api/ready", timeout=2).is_success:
                return
        except httpx.TransportError as error:
            if "CERTIFICATE_VERIFY_FAILED" in str(error):
                raise RuntimeError("The HTTPS client did not receive a certificate it could validate.") from error
        sleep(.4)
    raise RuntimeError("HTTPS gateway readiness timed out.")


def verify_maximum_analysis(client, options, sample, checkpoint, resolution):
    pixels = np.random.default_rng(20261205).integers(0, 256, size=(1024, 2048, 3), dtype=np.uint8)
    png = io.BytesIO()
    Image.fromarray(pixels, "RGB").save(png, "PNG")
    file = ("synthetic-load.png", png.getvalue(), "image/png")
    started = perf_counter()
    prediction = client.post("/api/predict/auto", files={"file":file}, timeout=180)
    assert prediction.is_success, prediction.status_code
    result = prediction.json()
    assert result["patch_count"] == 512
    elapsed = perf_counter() - started
    form = {"model":"philippines_convnext_tiny", "checkpoint_sha256":checkpoint, "mode":"entire", "resolution":str(resolution),
            "targets":json.dumps([[row["row"], row["column"], row["predicted_class"]] for row in result["patches"]])}

    def interactive():
        with httpx.Client(**options) as session:
            timings = []
            for _ in range(12):
                before = perf_counter()
                response = session.post("/api/predict/auto", files={"file":("sample.png", sample, "image/png")})
                assert response.is_success, response.status_code
                timings.append((perf_counter() - before) * 1000)
            return float(np.percentile(timings, 95))

    with ThreadPoolExecutor(max_workers=1) as pool:
        with client.stream("POST", "/api/predict/grad-cam/stream", data=form, files={"file":file}, timeout=180) as stream:
            assert stream.is_success, stream.status_code
            assert json.loads(next(stream.iter_lines()))["event"] == "queued"
        started = perf_counter()
        with client.stream("POST", "/api/predict/grad-cam/stream", data=form, files={"file":file}, timeout=180) as stream:
            assert stream.is_success, stream.status_code
            latency = pool.submit(interactive)
            completed = 0
            for line in stream.iter_lines():
                event = json.loads(line)
                assert event["event"] != "error", event
                if event["event"] == "progress":
                    completed = event["completed"]
            assert completed == 512 and event["event"] == "done"
        p95 = latency.result()
    print(f"512-patch CPU inference {elapsed:.2f} s, 512-patch Grad-CAM at {resolution} x {resolution} {perf_counter() - started:.2f} s. "
          f"12 concurrent single-patch requests p95 {p95:.0f} ms. Early stream disconnect was exercised.", flush=True)


def check(stage, caddy, workload=False, resolution=7):
    assert verify(stage)
    with TemporaryDirectory(prefix="terrascope-gateway-test-") as temporary:
        directory = Path(temporary)
        cert, key, trust_path = certificates(directory)
        context = ssl.create_default_context(cafile=str(trust_path))
        staff = StaffStore(directory / "private-data/staff/auth.sqlite3")
        admin = add_account(staff, "https-admin", "Gateway Administrator", "administrator")
        first = add_account(staff, "https-first", "Gateway Researcher A", "reviewer")
        second = add_account(staff, "https-second", "Gateway Researcher B", "reviewer")
        gateway_port, backend_port = free_port(), free_port()
        origin = f"https://localhost:{gateway_port}" if caddy else f"http://127.0.0.1:{backend_port}"
        variables = {key: value for key, value in os.environ.items() if not key.startswith("TERRASCOPE_")}
        variables.update(TERRASCOPE_DATA_HOME=str(directory / "private-data"), PYTHONDONTWRITEBYTECODE="1")
        if caddy:
            variables.update(TERRASCOPE_HTTPS_ORIGIN=origin, TERRASCOPE_ALLOWED_HOSTS="localhost",
                             TERRASCOPE_BACKEND_PORT=str(backend_port), TERRASCOPE_API_TOKEN=secrets.token_urlsafe(48),
                             TERRASCOPE_TLS_CERT=cert.as_posix(), TERRASCOPE_TLS_KEY=key.as_posix())
        caddy_config = ["--config", "deployment/Caddyfile", "--adapter", "caddyfile"]
        caddy_env = {**variables, "APPDATA": str(directory / "proxy-data"), "XDG_DATA_HOME": str(directory / "proxy-data"),
                     "XDG_CONFIG_HOME": str(directory / "proxy-config")}
        logs = [directory / "uvicorn.log", directory / "caddy.log"]
        with logs[0].open("w+") as backend_log, logs[1].open("w+") as caddy_log:
            if caddy:
                subprocess.run([str(caddy), "validate", *caddy_config], cwd=stage, env=caddy_env, stdout=caddy_log,
                               stderr=caddy_log, check=True)
            stop = directory / "stop-backend"
            launcher = """
import sys, threading, time, uvicorn
from pathlib import Path
stop = Path(sys.argv[2])
server = uvicorn.Server(uvicorn.Config('backend.main:app', host='127.0.0.1', port=int(sys.argv[1]),
                                      proxy_headers=True, forwarded_allow_ips='127.0.0.1', access_log=False))
def wait_for_stop():
    while not stop.exists():
        time.sleep(.1)
    server.should_exit = True
threading.Thread(target=wait_for_stop, daemon=True).start()
server.run()
"""
            backend = subprocess.Popen([sys.executable, "-c", launcher, str(backend_port), str(stop)], cwd=stage,
                                       env=variables, stdout=backend_log, stderr=backend_log)
            processes = [backend]
            if caddy:
                processes.insert(0, subprocess.Popen([str(caddy), "run", *caddy_config], cwd=stage, env=caddy_env,
                                                     stdout=caddy_log, stderr=caddy_log))
            start = perf_counter()
            options = {"base_url": origin, "verify": context, "timeout": 40, "trust_env": False}
            try:
                with httpx.Client(**options) as guest, httpx.Client(**options) as a, httpx.Client(**options) as b, httpx.Client(**options) as owner:
                    wait_for_gateway(guest, processes)
                    print(f"{'HTTPS' if caddy else 'Local HTTP'} stage ready in {perf_counter() - start:.2f} seconds.", flush=True)
                    assert guest.get("/").is_success and guest.get("/api/health").json()["available_models"] == 1
                    assert guest.get("/api/studio/overview").status_code == guest.get("/api/workspace/analyses").status_code == 401
                    assert guest.get("/api/metrics").json()["philippines"][0]["test_images"] == 756
                    if caddy:
                        with httpx.Client(trust_env=False) as direct:
                            assert direct.get(f"http://127.0.0.1:{backend_port}/", headers={"Host": f"localhost:{gateway_port}"}).status_code == 403
                    for client, account in ((a, first), (b, second), (owner, admin)):
                        response = sign_in(client, *account)
                        assert response.is_success
                        if caddy:
                            assert "secure" in response.headers["set-cookie"].lower()
                    assert owner.get("/api/staff/researchers").is_success
                    assert a.get("/api/staff/researchers").status_code == 403
                    assert a.get("/api/studio/overview").is_success
                    assert a.post("/api/studio/split-jobs", json={"taxonomy":"remapped"}).status_code == 403
                    sample = (stage / "frontend/assets/philippine-patches/Forest.png").read_bytes()
                    result = a.post("/api/predict/auto", headers={"Origin": origin}, files={"file": ("Forest.png", sample, "image/png")})
                    assert result.is_success, result.status_code
                    analysis = result.json()
                    assert analysis["predicted_class"] == "Forest" and 0 <= analysis["original_confidence"] <= 1
                    identifier = analysis["analysis_id"]
                    route = f"/api/workspace/analyses/{identifier}"
                    assert a.put(route, headers={"Origin": origin}, json={"summary":{"predicted_class":"River"}}).is_success
                    assert b.get(route).status_code == owner.get(route).status_code == 404
                    export = a.post(route + "/exports/json", headers={"Origin": origin}).json()
                    assert export["inference_provenance"] == "server_recorded"
                    assert export["original_confidence"] == analysis["original_confidence"] and export["predicted_class"] == "Forest"
                    assert b.post("/api/analysis/report", json={"id": identifier}).status_code == 404
                    assert a.post("/api/analysis/report", json={"id": identifier}).content.startswith(b"%PDF")
                    assert a.post(route + "/exports/json", headers={"Origin": "https://elsewhere.invalid"}).status_code == 403
                    explain = "/api/predict/grad-cam/stream"
                    form = {"model": analysis["model"], "checkpoint_sha256":analysis["checkpoint_sha256"],
                            "analysis_id":identifier, "targets":json.dumps([[0, 0, analysis["predicted_class"]]])}
                    source = {"file": ("Forest.png", sample, "image/png")}
                    other_file = {"file": ("wrong.png", (stage / "frontend/assets/philippine-patches/River.png").read_bytes(), "image/png")}
                    assert b.post(explain, files=source, data=form).status_code == 404
                    assert a.post(explain, files=other_file, data=form).status_code == 409
                    assert a.post(explain, files=source, data={**form, "targets":'[[0,0,"River"]]'}).status_code == 422
                    explanation = a.post(explain, files=source, data=form)
                    assert explanation.is_success and json.loads(explanation.text.splitlines()[-1])["event"] == "done"
                    archived = a.get(route).json()["assets"]["verified_grad_cam"]
                    assert archived["predicted_class"] == analysis["predicted_class"] and archived["heatmap_data_url"].startswith("data:image/png;base64,")
                    verified_pdf = a.post("/api/analysis/report", json={"id": identifier})
                    assert verified_pdf.is_success and verified_pdf.content.startswith(b"%PDF")
                    assert owner.post(f"/api/staff/users/{first[0]['id']}/reviewer-access/suspend",json={"reason":"End of test"}).is_success
                    assert a.get(route).status_code == 401
                    if workload:
                        verify_maximum_analysis(guest, options, sample, analysis["checkpoint_sha256"], resolution)
                assert verify(stage)
                print("Four account contexts, private storage, inference and exports passed.", flush=True)
            finally:
                stop.touch()
                backend.wait(25)
                if caddy:
                    proxy = processes[0]
                    proxy.terminate()
                    proxy.wait(12)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    parser.add_argument("caddy", type=Path, nargs="?", help="Run behind Caddy if provided. Otherwise use local HTTP.")
    parser.add_argument("--workload", action="store_true", help="Also exercise maximum patch inference and Grad-CAM on synthetic imagery.")
    parser.add_argument("--resolution", type=int, choices=(7, 14, 28, 56), default=7)
    args = parser.parse_args()
    check(args.stage.resolve(), args.caddy.resolve() if args.caddy else None, args.workload, args.resolution)
