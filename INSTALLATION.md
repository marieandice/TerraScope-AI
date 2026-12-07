# Installation

## Windows setup

Use Windows 11 x64 and Python 3.13 x64. The source prototype was tested on Python 3.13.7 with CPU inference. A clone needs Git LFS to fetch the model weights. Allow several GB of free space for the Python environment, checkpoints, and local imagery.

Open PowerShell in this repository folder.

```powershell
git lfs install
git lfs pull
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-studio.txt
.\Start-TerraScope.bat
```

The first two commands apply to a clone with an LFS remote. The prepared local folder already contains the weights. [GitHub Git LFS documentation](https://docs.github.com/en/repositories/working-with-files/managing-large-files).

Open [TerraScope AI](http://127.0.0.1:8000/) and keep the server running. For a manual launch use:

```powershell
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

The [Windows constraints file](requirements-tested-win.txt) records versions from the source environment. The installation command uses the supported ranges in the main requirements.

## MySQL-backed workspace

Install MySQL Community Server 8.4 in addition to the Python dependencies above. Start MySQL and create two empty schemas with `utf8mb4_0900_bin` collation. The examples use `terrascope_staff` for accounts and `terrascope_studio` for Dataset Studio. Use a dedicated MySQL account with read and write privileges on both schemas. During initialization, it also needs privileges to create tables, views and triggers within the schemas and clean them up if initialization fails.

Copy the [connection example](deployment/windows/mysql-connection.example.json) outside the repository. Fill in your MySQL user, password, port and schema names. Use the port configured on your server. MySQL commonly listens on 3306 and the project demonstration uses 3307. Set the connection path and install the optional dependencies in PowerShell.

```powershell
$env:TERRASCOPE_MYSQL_CONFIG = 'C:\private\terrascope\mysql-connection.json'
.\.venv\Scripts\python.exe -m pip install -r requirements-mysql.txt
```

To migrate an existing workspace, stop TerraScope first. The migration expects `staff/auth.sqlite3` and `datasets/studio.sqlite3` under the source folder. Use a new private directory for the SQLite snapshots. After migration, continue using the original private files and dataset image directories so saved records can find their imagery.

```powershell
.\.venv\Scripts\python.exe -m tools.migrate_mysql --source 'C:\private\existing-workspace' --snapshots 'C:\private\terrascope\migration-snapshots'
```

For a fresh MySQL workspace, initialize empty SQLite stores in a temporary folder and use them as the migration source.

```powershell
$bootstrap = Join-Path $env:TEMP ('terrascope-bootstrap-' + [guid]::NewGuid())
.\.venv\Scripts\python.exe -c "from pathlib import Path; from sys import argv; from backend.staff_auth import StaffStore; from backend.studio_store import StudioStore; root = Path(argv[1]); StaffStore(path=root/'staff'/'auth.sqlite3'); StudioStore(root=root/'datasets')" $bootstrap
.\.venv\Scripts\python.exe -m tools.migrate_mysql --source $bootstrap --snapshots (Join-Path $bootstrap 'snapshots')
```

Start TerraScope with `Start-TerraScope.bat` in that same PowerShell window. If TerraScope was already running with SQLite, stop that server first so the new process reads the MySQL configuration. Check `database_engine` at [the local readiness endpoint](http://127.0.0.1:8000/api/ready) or view **Technologies Used** on the About page. Create an administrator for a fresh workspace using the account setup below.

### Build the Windows MySQL launcher

The launcher uses the existing Python environment and MySQL configuration. Install the .NET 10 SDK and [WebView2 Runtime](https://learn.microsoft.com/microsoft-edge/webview2/concepts/distribution) on the Windows x64 build machine.

```powershell
dotnet publish deployment/windows/TerraScopeAI.csproj -c Release -r win-x64 --self-contained true --artifacts-path output/mysql-build-cache -p:TerraScopeMySqlLauncher=true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -o output/mysql-build
Copy-Item output/mysql-build/TerraScopeAI-MySQL.exe output/TerraScopeAI-MySQL.exe
.\output\TerraScopeAI-MySQL.exe
```

Use the same PowerShell session so the launcher inherits `TERRASCOPE_MYSQL_CONFIG`. The launcher also checks `%LOCALAPPDATA%\TerraScope MySQL\connection.json` when that variable is unset. Keep the EXE in the project’s `output` folder. If the SDK host pack is missing `singlefilehost.exe`, obtain it from the matching `Microsoft.NETCore.App.Host.win-x64` package and pass its path as `-p:SingleFileHostSourcePath=<absolute-path>`.

The EXE opens the same local app as the browser and requires the project files, installed Python packages and a configured MySQL instance. [Inspect the workspace in DBeaver](USER_GUIDE.md#inspect-collection-history-in-dbeaver).

## Private settings and accounts

TerraScope reads process environment variables. [.env.example](.env.example) shows valid settings. Set them in the same PowerShell window used to launch the app.

```powershell
$env:TERRASCOPE_DATA_HOME = Join-Path $env:LOCALAPPDATA 'TerraScopeAI'
New-Item -ItemType Directory -Force $env:TERRASCOPE_DATA_HOME | Out-Null
.\.venv\Scripts\python.exe -m tools.create_staff_admin
```

Choose a unique password with at least 12 characters. Password input is hidden. Use the same data directory to retain accounts and records across restarts. Guests can use built-in samples without setting up a staff account.

## Optional online imagery

1. Register a Google Cloud project for Earth Engine and grant access to your identity.
2. Set `$env:TERRASCOPE_EE_PROJECT` to your project ID. Set `$env:GOOGLE_APPLICATION_CREDENTIALS` to a credential file outside the repository or configure Application Default Credentials.
3. Install `requirements-earth-engine.txt` and restart. [Earth Engine authentication](https://developers.google.com/earth-engine/guides/auth).
4. For optional Esri imagery, enter your key in **Settings**. It applies to the browser basemap. Earth Engine supplies the pixels used for classification.

Manual uploads and built-in samples work without Earth Engine. Offline geographic outlines cover basemap outages.

## Test and troubleshoot

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -p 'test_*.py' -v
```

Use a disposable `TERRASCOPE_DATA_HOME` for testing. For browser smoke tests, install Node.js and run `npm install --no-save --no-package-lock playwright-core`. With Chrome installed, set `$env:TERRASCOPE_TEST_BROWSER = 'chrome'` and run `.\.venv\Scripts\python.exe -m tests.run_browser_smoke`.

- **Port busy** — Close the other service or start Uvicorn with `--port 8001` and open that port.
- **Models unavailable** — Run `git lfs pull` in the clone and compare `Get-FileHash models\*.pth -Algorithm SHA256` with the [checkpoint hashes](models/SHA256SUMS.txt).
- **Dataset Studio empty** — Collect patches after configuring Earth Engine or use an authorized image archive and manifest.
- **Earth Engine unavailable** — Check project access and credentials. Try a wider date range or different area if scenes are too cloudy.
- **Page opens as a local file** — Open the server’s HTTP address and check `/api/ready` if it fails to load.
