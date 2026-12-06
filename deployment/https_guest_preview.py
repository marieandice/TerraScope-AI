"""Share a temporary, invitation-only Guest demonstration over HTTPS."""

import argparse
from http.cookies import SimpleCookie
from hmac import compare_digest
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
from time import monotonic, sleep
from threading import Thread

from lan_guest_preview import GuestPreview


COOKIE = "__Host-terrascope-preview"
TUNNEL = re.compile(r"https://([a-z0-9-]+\.trycloudflare\.com)(?=\s|$)")


class InvitationPreview:
    def __init__(self, application, host, admission, browser_token):
        self.application = application
        self.host = host.encode("ascii")
        self.admission = "/join/" + admission
        self.browser_token = browser_token

    async def __call__(self, scope, receive, send):
        from starlette.requests import Request
        from starlette.responses import HTMLResponse, RedirectResponse

        if scope["type"] != "http":
            await self.application(scope, receive, send)
            return
        request = Request(scope, receive)
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        received = dict(scope["headers"])
        if (not scope.get("client") or scope["client"][0] != "127.0.0.1" or received.get(b"host") != self.host
                or received.get(b"x-forwarded-proto") != b"https"):
            await HTMLResponse("Use the HTTPS TerraScope invitation link.", 403, headers=headers)(scope, receive, send)
        elif request.method == "GET" and compare_digest(scope["path"].encode(), self.admission.encode()):
            response = RedirectResponse("/", 303, headers=headers)
            response.set_cookie(COOKIE, self.browser_token, max_age=28800, secure=True, httponly=True, samesite="lax", path="/")
            await response(scope, receive, send)
        else:
            cookies = SimpleCookie()
            cookies.load(request.headers.get("cookie", ""))
            token = cookies[COOKIE].value if COOKIE in cookies else ""
            if not compare_digest(token.encode(), self.browser_token.encode()):
                message = "<title>TerraScope AI</title><h1>TerraScope AI</h1><p>Open the invitation link to use this Guest preview.</p>"
                await HTMLResponse(message, 403, headers=headers)(scope, receive, send)
                return

            async def no_cache(message):
                if message["type"] == "http.response.start":
                    message["headers"] = [(key, value) for key, value in message["headers"]
                                          if key not in {b"cache-control", b"referrer-policy"}]
                    message["headers"].extend((key.lower().encode(), value.encode()) for key, value in headers.items())
                await send(message)

            await self.application({**scope, "scheme": "https"}, receive, no_cache)


def prepare_frontend(stage, run):
    frontend = run / "frontend"
    shutil.copytree(stage / "frontend", frontend, ignore=shutil.ignore_patterns("philippine-patches", "figma-gallery"))
    if (frontend / "esri-config.js").read_bytes().strip() != b"window.TERRASCOPE_WORLD_IMAGERY_KEY = '';":
        raise ValueError("Use a verified stage with blank imagery credentials.")
    edits = {
        "analysis.js": [("assets/philippine-patches/Cropland.png", "assets/classes/AnnualCrop.jpg")],
        "analysis-report.js": [("TerraScope Philippine Sentinel-2 sample", "EuroSAT Sentinel-2 reference sample")],
        "dashboard.js": [("assets/figma-gallery/forest.webp", "assets/classes/Forest.jpg")],
        "app.js": [
            ("const image = philippine ? `philippine-patches/${raw}.png` : `figma-gallery/${asset}.webp`;",
             "const image = `classes/${({Cropland:'AnnualCrop', Grassland:'Pasture'})[raw] || raw}.jpg`;"),
            ("const imageDescription = philippine ? 'Philippine satellite patch' : 'reference satellite image';",
             "const imageDescription = 'EuroSAT reference image';"),
            ("Examples for the Philippine model’s eight classes", "EuroSAT references for the Philippine model’s eight classes"),
            ("Philippine reference patches illustrate the eight land-cover classes.", "EuroSAT reference images illustrate the eight land-cover classes."),
            ("Reference imagery: Esri World Imagery. These patches illustrate visual characteristics. See the Philippine Satellite Dataset tab for Philippine examples.",
             "Reference imagery: EuroSAT. These patches illustrate visual characteristics."),
        ],
    }
    for relative, changes in edits.items():
        file = frontend / relative
        content = file.read_text(encoding="utf-8")
        for before, after in changes:
            if before not in content:
                raise ValueError(f"The staged {relative} differs from the expected Guest preview source.")
            content = content.replace(before, after)
        file.write_text(content, encoding="utf-8")
    index = frontend / "index.html"
    html = index.read_text(encoding="utf-8").replace("</head>",
        '<meta name="robots" content="noindex, nofollow">\n</head>')
    index.write_text(html, encoding="utf-8")
    return frontend


def tunnel_address(process, log):
    deadline = monotonic() + 28
    while monotonic() < deadline:
        if log.is_file():
            found = TUNNEL.search(log.read_text(encoding="utf-8", errors="replace"))
            if found:
                return found[1]
        if process.poll() is not None:
            break
        sleep(.35)
    raise RuntimeError("Could not obtain an HTTPS tunnel. Check tunnel.log in the run directory.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True, help="Verify this directory with tools.stage_release first.")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--cloudflared", type=Path, required=True)
    parser.add_argument("--protocol", choices=("quic", "http2"), default="quic")
    args = parser.parse_args()
    stage, run = args.stage.resolve(), args.run_dir.resolve()
    if not (stage / "release-manifest.json").is_file() or run.is_relative_to(stage):
        parser.error("Choose a verified stage and a separate new run directory.")
    run.mkdir(parents=True, exist_ok=False)
    public_frontend = prepare_frontend(stage, run)
    sys.path.insert(0, str(stage))
    sys.dont_write_bytecode = True
    import uvicorn

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        tunnel_log = run / "tunnel.log"
        environment = {k:v for k,v in os.environ.items() if not k.startswith("TUNNEL_")}
        with tunnel_log.open("w", encoding="utf-8") as log:
            process = subprocess.Popen([str(args.cloudflared.resolve()), "tunnel", "--no-autoupdate", "--protocol", args.protocol,
                                        "--url", f"http://127.0.0.1:{port}"], cwd=run, env=environment, stdout=log, stderr=log,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            try:
                host = tunnel_address(process, tunnel_log)
                for name in ("TERRASCOPE_AUTH_DB", "TERRASCOPE_DATASET_DIR", "TERRASCOPE_HTTPS_ORIGIN", "TERRASCOPE_EE_PROJECT"):
                    os.environ.pop(name, None)
                admin_token = secrets.token_urlsafe(32)
                admission = secrets.token_urlsafe(24)
                os.environ.update(TERRASCOPE_DATA_HOME=str(run / "guest-data"), TERRASCOPE_ALLOWED_HOSTS=host,
                    TERRASCOPE_API_TOKEN=admin_token, TERRASCOPE_HEAVY_REQUESTS_PER_MINUTE="16",
                    TERRASCOPE_INTERACTIVE_SLOTS="1", CUDA_VISIBLE_DEVICES="-1")
                from backend import config
                config.FRONTEND = public_frontend
                from backend.main import app

                guest = GuestPreview(app, ipaddress.IPv4Network("127.0.0.1/32"), host, admin_token)
                guarded = InvitationPreview(guest, host, admission, secrets.token_urlsafe(32))
                server = uvicorn.Server(uvicorn.Config(guarded, access_log=False, proxy_headers=False))
                (run / "invitation.json").write_text(json.dumps({"origin": f"https://{host}", "invite": f"https://{host}/join/{admission}"}), encoding="utf-8")

                def stop_when_requested():
                    while not (run / "stop").is_file() and process.poll() is None:
                        sleep(.5)
                    server.should_exit = True

                Thread(target=stop_when_requested, daemon=True).start()
                server.run(sockets=[listener])
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(10)
                    except subprocess.TimeoutExpired:
                        process.kill()


if __name__ == "__main__":
    main()
