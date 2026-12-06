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
