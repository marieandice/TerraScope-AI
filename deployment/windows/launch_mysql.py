"""Start the configured MySQL-backed TerraScope server for the Windows launcher."""

import os
from pathlib import Path
import subprocess
import sys
import traceback


def main():
    log_file = Path(os.environ["TERRASCOPE_LAUNCH_LOG"])
    with log_file.open("w", encoding="utf-8", buffering=1) as log:
        normal_output, normal_errors = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = log
        try:
            start_mysql = Path(__file__).with_name("Start-MySQL.ps1")
            subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                 "-File", str(start_mysql), "-Config", os.environ["TERRASCOPE_MYSQL_CONFIG"]],
                stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW, timeout=75, check=True,
            )
            import uvicorn

            uvicorn.run("backend.main:app", host="127.0.0.1", port=int(sys.argv[1]), access_log=False)
        except Exception:
            traceback.print_exc(file=log)
            raise SystemExit(1) from None
        finally:
            sys.stdout, sys.stderr = normal_output, normal_errors


if __name__ == "__main__":
    main()
