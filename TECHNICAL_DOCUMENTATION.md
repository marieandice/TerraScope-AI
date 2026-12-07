# Technical Documentation

## Application and storage

`backend/main.py` starts FastAPI, serves `frontend/` same-origin, initializes the model registry, and wires analysis, staff and dataset APIs. `frontend/app.js` owns the shell and hash routes. Separate modules handle analysis, geographic maps, Dataset Studio, staff UI, reporting, and theme. Leaflet, fonts and offline geographic data are bundled.

`backend/staff_auth.py` and `backend/workspace.py` manage staff accounts and owner-scoped workspaces. Set `TERRASCOPE_MYSQL_CONFIG` to use MySQL 8.4 through `backend/mysql_store.py`. The staff schema stores accounts, session hashes, notifications, activity, profile photos and workspace records. Dataset Studio uses a second schema for collection jobs, patch metadata, labels and review events. Original analysis and patch imagery live in private files. A workspace without MySQL configuration uses local SQLite stores. Guests keep saved results in browser IndexedDB.

`tools/migrate_mysql.py` snapshots both SQLite databases, loads their records into empty MySQL schemas and verifies the copied rows. MySQL schema definitions and Dataset Studio triggers are in `backend/mysql_schema/`. DBeaver is an independent client for inspecting the database tables. FastAPI and the Studio scheduler connect to MySQL directly.

The MySQL Windows launcher in `deployment/windows/` opens the loopback application in WebView2 and checks that the service reports MySQL before loading the interface. It can start the local services using the existing project installation. [Installation and launcher build instructions](INSTALLATION.md#mysql-backed-workspace).

## Model and inference

`backend/model_loader.py` defines the baseline CNN, constructs TorchVision or timm architectures, and loads trusted state dictionaries from the [model registry](backend/config.py). `backend/inference.py` validates image sizes (50 MiB upload cap), reads geographic metadata and masks, and produces single- or multi-patch results. It screens out masked tiles, batches valid inputs, and preserves patch coordinates and footprints when georeferencing is available.

The deployed Philippine model is a grouped ConvNeXt-Tiny. It resizes RGB inputs to 224 × 224 with bicubic resampling and applies the recorded normalization. The target source patch is 64 × 64 pixels at 10 m per pixel. Grouped logits merge AnnualCrop and PermanentCrop into Cropland, and HerbaceousVegetation and Pasture into Grassland. The six other labels are Forest, Highway, Industrial, Residential, River and SeaLake. The original EuroSAT checkpoint retains ten labels for its benchmark.

`backend/gradcam.py` differentiates the target class score with respect to the last depthwise convolution in the chosen ConvNeXt stage. Native feature map sizes are 7, 14, 28 or 56 pixels square. Grad-CAM uses spatially averaged gradients. Layer-CAM uses positive spatial gradients. Valid tiles can be stitched into the original image grid. `frontend/gradcam.js` handles request progress, cancellation and visualization.

## Dataset pipeline

`backend/sentinel.py` requests Sentinel-2 L2A harmonized RGB bands B4, B3 and B2 and scene classification data. `backend/studio_jobs.py` cuts projected 10 m windows into 64 × 64 PNGs and screens for invalid pixels, unsuitable quality and duplicates. `backend/studio_store.py` preserves provenance and separate candidate, AI and human labels. `backend/studio_split.py` groups geographically related patches and protects historical holdouts. `backend/studio_transfer.py` manages manifest-backed import and export. Word batches use `backend/offline_review.py` and `backend/offline_word.py`.

The frozen Kaggle notebook is the fine-tuning workflow. It loads the separately supplied archive and reference checkpoint, verifies hashes and split membership, applies training-only augmentation, and evaluates the frozen model on its held-out partition. The [workflow diagram](docs/figures/06_Dataset_preparation_workflow.png) shows the EuroSAT and Philippine paths.

## API reference

FastAPI serves [OpenAPI documentation locally](http://127.0.0.1:8000/docs). The main route groups are:

- **Readiness and results** — `GET /api/ready`, `/api/health`, `/api/models` and `/api/metrics`.
- **Analysis** — `POST /api/image-preview`, `/api/predict/auto`, `/api/predict/multi-patch`, `/api/predict/grad-cam/stream` and `/api/analysis/report`.
- **Imagery** — `GET /api/imagery/selection`, `POST /api/imagery/sentinel`.
- **Staff and approvals** — `/api/staff/session`, `/login`, `/profile`, `/password`, `/reviewer-registration`, `/reviewer-applications` and `/notifications` under the staff prefix.
- **Private workspace** — `/api/workspace/analyses` and `/api/workspace/places`. Stored analysis routes support originals, report downloads and deletions.
- **Dataset Studio** — `/api/studio/overview`, `/jobs`, `/patches`, `/review`, `/split-jobs`, `/export-jobs` and `/offline` under the Studio prefix.

## Authentication and configuration

Staff passwords are hashed with Argon2. Session credentials are stored as hashes server-side. The browser receives an HttpOnly session cookie, with CSRF checks on protected mutations. Routes resolve user identity and scope from the session. Account decisions and staff changes are recorded in audit history. Approval is required before a Researcher can use assigned dataset functions. An Administrator manages official shared imports, remapping and splits.

[Configuration examples](.env.example) cover local defaults. Production secrets belong in the process environment or private credential files. Local HTTP binds to loopback. HTTPS and signing need separate configuration for external clients.
