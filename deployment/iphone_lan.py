"""Run the existing TerraScope account server on desktop HTTP and private Wi-Fi HTTPS."""

import argparse
from hashlib import sha256
from ipaddress import IPv4Address, IPv4Network
import os
from pathlib import Path
import secrets
from shutil import which
import socket
import ssl
import subprocess
import sys
from threading import Thread
from time import sleep

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def port_number(value):
    port = int(value)
    if not 1024 <= port <= 65535:
        raise argparse.ArgumentTypeError("Choose a port from 1024 to 65535.")
    return port


def describe_server(gateway, server, origin, directory):
    root = directory / "pki" / "authorities" / "local" / "root.crt"
    while gateway.poll() is None and not server.should_exit:
        if root.is_file():
            certificate = ssl.PEM_cert_to_DER_cert(root.read_text(encoding="ascii"))
            trust_file = directory.parent / "TerraScope-iPhone-Root.cer"
            trust_file.write_bytes(certificate)
            print(f"iPhone HTTPS address: {origin}", flush=True)
            print(f"Public root certificate for your iPhone: {trust_file}", flush=True)
            print(f"Certificate SHA-256: {sha256(certificate).hexdigest()}", flush=True)
            print("Keep this launcher running while collecting patches or using the app.", flush=True)
            break
        sleep(.25)
    gateway.wait()
    server.should_exit = True


def launch():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip", type=IPv4Address, required=True, help="Windows private Wi-Fi IPv4 address")
    parser.add_argument("--caddy", type=Path, default=which("caddy"), help="Path to the Caddy Windows executable")
    parser.add_argument("--port", type=port_number, default=8443, help="iPhone HTTPS port")
    parser.add_argument("--desktop-port", type=port_number, default=8000, help="Existing loopback desktop HTTP port")
    parser.add_argument("--tls-dir", type=Path,
                        default=Path(os.getenv("LOCALAPPDATA") or Path.home()) / "TerraScope AI" / "iPhone TLS")
    args = parser.parse_args()
    if not any(args.ip in network for network in PRIVATE):
        parser.error("Select the Windows Wi-Fi IPv4 address on your private network.")
    if not args.caddy or not Path(args.caddy).is_file():
        parser.error("Install the free Caddy Windows executable or pass its path using --caddy.")
    address = str(args.ip)
    origin = f"https://{address}:{args.port}"
    tls_storage = args.tls_dir.resolve() / "certificates"
    if tls_storage.is_relative_to(ROOT / "frontend"):
        parser.error("TLS certificate storage must stay outside the public frontend.")
    with socket.socket() as desktop, socket.socket() as phone_check:
        try:
            desktop.bind(("127.0.0.1", args.desktop_port))
            phone_check.bind((address, args.port))
        except OSError as error:
            parser.error(f"Could not bind the desktop or iPhone address: {error}. Stop the existing server gracefully if it is using the desktop port.")
        phone_check.close()
        desktop.listen()
        caddy = [str(Path(args.caddy).resolve()), "--config", str(ROOT / "deployment" / "Caddyfile.iphone"),
                 "--adapter", "caddyfile"]
        variables = {
            "TERRASCOPE_HTTPS_ORIGIN": origin,
            "TERRASCOPE_GATEWAY_BIND": address,
            "TERRASCOPE_ALLOWED_HOSTS": f"127.0.0.1,{address}",
            "TERRASCOPE_API_TOKEN": secrets.token_urlsafe(48),
            "TERRASCOPE_BACKEND_PORT": str(args.desktop_port),
            "TERRASCOPE_LOCAL_DESKTOP_PORT": str(args.desktop_port),
            "TERRASCOPE_IOS_TLS_STORAGE": tls_storage.as_posix(),
        }
        tls_storage.mkdir(parents=True, exist_ok=True)
        # The desktop and iPhone routes share one FastAPI process and one Dataset Studio scheduler.
        os.chdir(ROOT)
        sys.path.insert(0, str(ROOT))
        os.environ.update(variables)
        import uvicorn

        subprocess.run([caddy[0], "validate", *caddy[1:]], check=True)
        gateway = subprocess.Popen([caddy[0], "run", *caddy[1:]],
                                   creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
        server = uvicorn.Server(uvicorn.Config("backend.main:app", proxy_headers=True,
                                               forwarded_allow_ips="127.0.0.1", access_log=False))
        Thread(target=describe_server, args=(gateway, server, origin, tls_storage), daemon=True).start()
        print(f"Desktop address: http://127.0.0.1:{args.desktop_port}/", flush=True)
        try:
            server.run(sockets=[desktop])
        except KeyboardInterrupt:
            pass
        finally:
            if gateway.poll() is None:
                gateway.terminate()
                gateway.wait(timeout=10)


if __name__ == "__main__":
    launch()
