"""Loopback FastAPI engine for the private Windows preview."""

import argparse
import json
import os
from pathlib import Path
import socket
from threading import Event, Thread


def bind_loopback(port):
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        listener.bind(("127.0.0.1", port))
    except OSError as error:
        if not port or error.winerror not in (10013, 10048):
            listener.close()
            raise
        listener.bind(("127.0.0.1", 0))
    listener.listen(socket.SOMAXCONN)
    return listener


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-home", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--port", type=int, default=8171)
    parser.add_argument("--create-admin", action="store_true")
    parser.add_argument("--create-admin-from-stdin", action="store_true")
    args = parser.parse_args()
    data_home = args.data_home.resolve()
    os.environ["TERRASCOPE_DATA_HOME"] = str(data_home)
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    for key in ("TERRASCOPE_AUTH_DB", "TERRASCOPE_DATASET_DIR", "TERRASCOPE_HTTPS_ORIGIN",
                "TERRASCOPE_ALLOWED_HOSTS", "TERRASCOPE_AUTH_SECURE_COOKIE", "TERRASCOPE_API_TOKEN"):
        os.environ.pop(key, None)
    if args.create_admin or args.create_admin_from_stdin:
        from tools.create_staff_admin import main as create_admin
        create_admin(from_stdin=args.create_admin_from_stdin)
        return
    if args.run_dir is None or not args.run_dir.is_dir():
        parser.error("The desktop launcher must provide a fresh run directory.")

    import uvicorn

    with bind_loopback(args.port) as listener:
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config("backend.main:app", host="127.0.0.1", port=port,
                                               access_log=False, proxy_headers=False))
        finished = Event()

        def stop_when_requested():
            while not finished.wait(.2):
                if (args.run_dir / "stop").is_file():
                    server.should_exit = True
                    return

        receipt = args.run_dir / "ready.json"
        temporary = receipt.with_suffix(".tmp")
        temporary.write_text(json.dumps({"port":port,"pid":os.getpid()}), encoding="utf-8")
        temporary.replace(receipt)
        Thread(target=stop_when_requested, daemon=True).start()
        try:
            server.run(sockets=[listener])
        finally:
            finished.set()
        if not server.started:
            raise SystemExit("TerraScope Engine failed to start.")


if __name__ == "__main__":
    main()
