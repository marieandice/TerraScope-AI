"""Run a guest-only copy of TerraScope for a same-Wi-Fi Safari demonstration."""

import argparse
import ipaddress
import os
from pathlib import Path
import secrets
import sys


READ = {"/api/health", "/api/ready", "/api/models", "/api/metrics", "/api/imagery/selection", "/api/staff/session"}
WRITE = {"/api/image-preview", "/api/predict", "/api/predict/auto", "/api/predict/multi-patch",
         "/api/predict/grad-cam", "/api/predict/grad-cam/stream", "/api/analysis/report"}


class GuestPreview:
    def __init__(self, application, subnet, host, token):
        self.application = application
        self.subnet = subnet
        self.host = host.encode("ascii")
        self.token = b"Bearer " + token.encode("ascii")

    async def __call__(self, scope, receive, send):
        from starlette.responses import JSONResponse

        if scope["type"] == "lifespan":
            await self.application(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = dict(scope["headers"])
        peer = ipaddress.ip_address(scope["client"][0])
        if peer not in self.subnet or headers.get(b"host") != self.host:
            response = JSONResponse({"detail": "Open the preview using its Wi-Fi address."}, status_code=403)
        else:
            method, path = scope["method"], scope["path"]
            readable = method in {"GET", "HEAD"} and (not path.startswith("/api/") or path in READ
                or (path.startswith("/api/calibration/") and path.endswith("/reliability.png")))
            if readable or (method == "POST" and path in WRITE):
                forwarded = [(key, value) for key, value in scope["headers"] if key not in
                             {b"authorization", b"cookie", b"x-terrascope-csrf", b"x-terrascope-account"}]
                forwarded.extend(((b"authorization", self.token), (b"x-terrascope-account", b"guest")))
                await self.application({**scope, "headers": forwarded}, receive, send)
                return
            response = JSONResponse({"detail": "This Wi-Fi preview supports Guest satellite analysis only."}, status_code=403)
        await response(scope, receive, send)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", required=True, help="Private Wi-Fi IPv4 address and network prefix.")
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--data-home", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8185)
    args = parser.parse_args()
    interface = ipaddress.IPv4Interface(args.interface)
    private_networks = [ipaddress.IPv4Network(network) for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
    if interface.network.num_addresses > 256 or not any(interface.network.subnet_of(network) for network in private_networks):
        parser.error("Choose the private Wi-Fi interface with a subnet of 256 addresses or fewer.")
    stage, data_home = args.stage.resolve(), args.data_home.resolve()
    if not (stage / "release-manifest.json").is_file() or (stage / "frontend/esri-config.js").read_bytes().strip() != b"window.TERRASCOPE_WORLD_IMAGERY_KEY = '';":
        parser.error("Use a verified, credential-free TerraScope stage.")
    if data_home.exists() or data_home.is_relative_to(stage):
        parser.error("Use a fresh data directory outside the application stage.")

    for name in ("TERRASCOPE_AUTH_DB", "TERRASCOPE_DATASET_DIR", "TERRASCOPE_HTTPS_ORIGIN", "TERRASCOPE_EE_PROJECT"):
        os.environ.pop(name, None)
    token = secrets.token_urlsafe(32)
    os.environ.update(TERRASCOPE_DATA_HOME=str(data_home), TERRASCOPE_ALLOWED_HOSTS=str(interface.ip),
                      TERRASCOPE_API_TOKEN=token, CUDA_VISIBLE_DEVICES="-1")
    sys.path.insert(0, str(stage))
    sys.dont_write_bytecode = True
    import uvicorn
    from backend.main import app

    host = f"{interface.ip}:{args.port}"
    application = GuestPreview(app, interface.network, host, token)
    uvicorn.run(application, host=str(interface.ip), port=args.port, access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
