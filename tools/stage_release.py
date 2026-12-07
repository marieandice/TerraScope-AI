"""Prepare and verify a private release rehearsal folder from an explicit allowlist."""

import argparse
import json
import shutil
from hashlib import file_digest
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.config import MODEL_SPECS, PHILIPPINE_MODEL_ID, ROOT


BACKEND_FILES = """
analysis_records analysis_report calibration config contributions gradcam inference main model_loader mysql_store offline_review_api
offline_review offline_word research_notifications research_studio reviewer_api runtime sentinel staff_api staff_auth
studio_api studio_collections studio_geo studio_jobs studio_queue studio_scope studio_split studio_store studio_transfer workspace
""".split()
FRONTEND_FILES = """
index.html about.css analysis.css contributions.css dashboard.css dataset.css dialogs.css philippines-map.css places.css staff.css
studio.css styles.css themes.css workspace.css about.js analysis-report.js analysis.js app.js confidence.js contributions.js
dashboard.js dialogs.js evaluation-results.js gradcam.js history-storage.js philippines-map.js places.js profile-photo.js
research-dataset.js reviewer.js staff.js studio.js theme.js workspace.js vendor/leaflet/LICENSE vendor/leaflet/leaflet.css
vendor/leaflet/leaflet.js assets/dashboard-aerial-hero.webp assets/satellite-scene.webp assets/staff-forest-river.webp
assets/staff-philippines.webp assets/philippines-basemap.webp assets/philippines-places.json assets/philippines-coastline.json
assets/GEONAMES-LICENSE.txt assets/terrascope-logo.png assets/terrascope.svg assets/world-countries.geojson assets/world-countries.js
assets/fonts/inter.woff2 assets/fonts/barlow-sc-400.woff2 assets/fonts/barlow-sc-600.woff2 assets/fonts/barlow-sc-700.woff2
assets/fonts/BARLOW-LICENSE.txt assets/fonts/INTER-LICENSE.txt assets/classes/LICENSE.txt
""".split()
CLASSES = "AnnualCrop Forest HerbaceousVegetation Highway Industrial Pasture PermanentCrop Residential River SeaLake".split()
PHILIPPINE_CLASSES = "Cropland Forest Grassland Highway Industrial Residential River SeaLake".split()
GALLERY = "annual-crop forest herbaceous highway industrial pasture permanent-crop residential river sea-lake".split()
RESULT_FILES = """
model_comparison.csv experiment3/experiment3_test_results.csv philippines/class_mapping.json philippines/demo_images.json
philippines/evaluation_details.json philippines/final_evaluation.json philippines/frozen_review_index.csv
philippines/model_config.json philippines/release.json philippines/run_summary.json philippines/studio_heldout.json
calibration/philippines_convnext_tiny.json calibration/philippines_convnext_tiny-reliability.png
""".split()
BASE_FILES = {
    "Start-TerraScope.bat", "README.md", "requirements.txt", "requirements-studio.txt", "requirements-earth-engine.txt",
    "requirements-tested-win.txt", "requirements-mysql.txt", "tools/create_staff_admin.py", "tools/backup_studio.py",
    "tools/backup_instance.py", "tools/migrate_mysql.py", "deployment/Caddyfile", "deployment/windows/Start-MySQL.ps1",
    "deployment/windows/Backup-MySQL.ps1",
    *(f"backend/mysql_schema/{name}.sql" for name in ("staff", "studio", "studio_triggers")),
    *(f"backend/{name}.py" for name in BACKEND_FILES),
    *(f"frontend/{name}" for name in FRONTEND_FILES),
    *(f"frontend/assets/classes/{name}.jpg" for name in CLASSES),
    *(f"frontend/assets/figma-gallery/{name}.webp" for name in GALLERY),
    *(f"frontend/assets/philippine-patches/{name}.png" for name in PHILIPPINE_CLASSES),
    *(f"results/{name}" for name in RESULT_FILES),
}
MODEL_FILES = {spec.id: f"models/{spec.checkpoint}" for spec in MODEL_SPECS}
MANIFEST = "release-manifest.json"
ESRI_CONFIG = "frontend/esri-config.js"
EMPTY_ESRI = b"window.TERRASCOPE_WORLD_IMAGERY_KEY = '';\n"


def checksum(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def verify(directory):
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    expected = BASE_FILES | {ESRI_CONFIG} | {MODEL_FILES[name] for name in manifest["models"]}
    files = manifest["sha256"]
    actual = {path.relative_to(directory).as_posix() for path in directory.rglob("*") if path.is_file()}
    if files.keys() != expected or actual != expected | {MANIFEST}:
        raise ValueError("The staged file list differs from the release allowlist.")
    for relative, digest in files.items():
        file = directory / relative
        if file.resolve() != file or checksum(file) != digest:
            raise ValueError(f"Staged file failed verification: {relative}")
    if (directory / ESRI_CONFIG).read_bytes() != EMPTY_ESRI:
        raise ValueError("The shared imagery configuration must use a blank key.")
    return len(files)


def stage(destination, models):
    if destination.exists():
        raise ValueError("Choose a new staging directory.")
    if destination.is_relative_to(ROOT / "frontend") or destination.is_relative_to(ROOT / "datasets") or destination.is_relative_to(ROOT / "staff"):
        raise ValueError("Keep release staging outside live application and data directories.")
    names = sorted(BASE_FILES | {MODEL_FILES[name] for name in models})
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="terrascope-stage-", dir=destination.parent) as temporary:
        directory = Path(temporary).resolve() / "release"
        checksums = {}
        for relative in names:
            source = ROOT / relative
            if source.resolve() != source or not source.is_file():
                raise ValueError(f"A required release file is missing or redirected: {relative}")
            target = directory / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            checksums[relative] = checksum(target)
        (directory / ESRI_CONFIG).write_bytes(EMPTY_ESRI)
        checksums[ESRI_CONFIG] = checksum(directory / ESRI_CONFIG)
        if PHILIPPINE_MODEL_ID in models:
            expected = json.loads((directory / "results/philippines/release.json").read_text(encoding="utf-8"))["checkpoint_sha256"]
            if checksums[MODEL_FILES[PHILIPPINE_MODEL_ID]] != expected:
                raise ValueError("The Philippine checkpoint does not match the recorded release digest.")
        (directory / MANIFEST).write_text(json.dumps({"models": models, "sha256": checksums}, indent=2) + "\n", encoding="utf-8")
        total = verify(directory)
        directory.rename(destination)
    return total


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("operation", choices=("create", "verify"))
    cli.add_argument("directory", type=Path)
    cli.add_argument("--model", action="append", choices=MODEL_FILES, default=[], help="Include one checkpoint for private verification.")
    args = cli.parse_args()
    try:
        directory = args.directory.resolve()
        count = stage(directory, sorted(set(args.model))) if args.operation == "create" else verify(directory)
    except (OSError, ValueError, KeyError) as error:
        cli.exit(1, f"{error}\n")
    print(f"Verified {count} allowlisted files in {directory}")


if __name__ == "__main__":
    main()
