# Repository Readiness Report

**Local academic submission review · 6 December 2026**

## Package contents

The repository contains the working FastAPI backend, browser frontend, source-based Windows launcher, deployment wrapper sources, tests, configuration examples, and dependency lists. It includes 19 research notebooks, historical collection cells, preprocessing scripts, model evaluation tools, verified aggregate results, and application screenshots. Notebook outputs were cleared in this copy.

The eight trained model files match the application registry and are tracked through Git LFS. They occupy about 780 MB. The rest of the checkout occupies about 25 MB before Git metadata and dependencies. The [SHA-256 manifest](models/SHA256SUMS.txt) covers all eight files. The validation-selected ensemble reuses member checkpoints.

The copy excludes account and annotation databases, cached or raw imagery archives, signing material, build outputs and package-management caches. The demos are small reference images. The split manifests and holdout references are retained so the code can display release evidence and protect held-out locations.

## Verified on the repository copy

- **Backend — 47 of 47 tests passed.** The suite exercised role and session permissions, account requests, workspace isolation, dataset review and export operations with fixtures, raster masks, provider fallback, and storage recovery.
- **Chrome — final smoke run passed.** Started the copied FastAPI app with temporary data, then checked Guest and staff navigation, sample analysis, explanations, PDF export, dataset import, and account workspaces. Restarted the server and confirmed stored analysis records and geographic annotations persisted. An earlier run timed out at a collector-map resize assertion. Two subsequent runs passed that check.
- **Evaluation — archived report checks passed.** The verifier recomputed class metrics from 756 archived predictions and checked the frozen manifests and deployed checkpoint. A CPU replay matched every archived predicted label. Of 6,048 probability values, 23 exceeded the absolute tolerance of 0.0001. The maximum absolute difference was 0.002465. The probability-tolerance check remains failed. See [CPU replay evidence](results/philippines/cpu_replay_audit.json) and [archived metrics](results/philippines/final_evaluation.json).
- **Repository integrity.** Checked model contents and hashes, notebook structure and cleared outputs, code syntax, documentation links, and Git LFS pointers. A targeted secret scan covered key and token patterns, private account files, and local profile identifiers. The copy leaves the bundled Esri key blank. Staff accounts are created at setup.

Tests ran on Windows with Python 3.13.7 and CPU using the existing tested application dependencies and separate test dependencies. The browser checks used Google Chrome.

## MySQL and Windows launcher update

The 7 December 2026 repository update adds the MySQL storage adapter and migration, a Windows launcher that opens the same MySQL workspace as the browser, and instructions for inspecting collection history in DBeaver.

- **SQLite compatibility** — All 47 regression tests passed on the updated repository copy.
- **MySQL workflows** — The application passed checks against separate MySQL rehearsal schemas for account permissions, profile photos, personal locations, collection progress, and research contribution approval.
- **Windows launcher build** — The MySQL launcher compiled as a single x64 Windows EXE. Building or using it requires the local project and configured MySQL workspace as described in [Installation](INSTALLATION.md#mysql-backed-workspace).

## Missing inputs and remaining checks

- **Live Earth Engine and Esri.** A new installation needs an authorized Earth Engine project and credentials for acquisition and an optional Esri key for its basemap. This copy was tested with controlled source and provider fixtures. Live credentials, provider quotas, and venue connectivity require a separate check.
- **Full training reproduction.** Retrieve the EuroSAT RGB archive and supply the authorized Philippine training and original results archives separately. This packaging run verified the frozen evaluation. A fresh rerun of training and the historical notebook experiments was outside the run.
- **Installation on another machine.** The package was checked using the existing Windows Python environment. A fresh dependency install, different Windows installations, Linux, GPU execution, and hosted deployment remain unverified here.
- **Windows installer and iPhone build.** Source is included for the deployment wrappers. Published installers, signing certificates, and a signed iPhone build are separate deliverables. Physical device installation and public hosting remain unverified in this pass.
- **Repository license.** The source has no repository-wide license declaration. Existing third-party notices are retained. The authors can choose a license and confirm which weights, imagery and records may be distributed before public publication.

For usage and dependencies, see [installation](INSTALLATION.md), [user guide](USER_GUIDE.md), and [technical documentation](TECHNICAL_DOCUMENTATION.md).
