# TerraScope AI

**AI-powered satellite imagery analysis for Philippine land-cover classification**

TerraScope AI is an academic Earth observation application for students, researchers, and planning personnel. It classifies satellite image patches, maps georeferenced results, and supports human verification of research datasets.

Developed by Jhanna Candice Marie S. Lauron and Ryvin Lorese A. Chin for CpE Elective 1 at Caraga State University – Cabadbaran Campus, under Engr. Issa Joyce C. Carsula.

## Objectives and features

- Make preliminary image interpretation accessible through a browser with JPG, PNG and GeoTIFF analysis, navigable maps, source validity masks, and JSON, GeoJSON and PDF exports.
- Benchmark models on ten EuroSAT RGB classes and evaluate geographic transfer to eight Philippine land-cover classes.
- Collect, screen, verify, remap and geographically partition Philippine Sentinel-2 imagery in Dataset Studio. Approved Researchers and Administrators have role-specific tools.
- Make predictions inspectable through class distributions, model comparison, per-class results, and Grad-CAM or Layer-CAM on selected patches, classes, or the entire image.

## Architecture

```mermaid
flowchart LR
    B[Browser or Windows desktop launcher] --> A[FastAPI]
    A --> I[Rasterio and patch inference]
    I --> M[PyTorch and timm models]
    I --> E[Grad-CAM and PDF reporting]
    A --> D[Dataset Studio jobs]
    D --> G[Google Earth Engine Sentinel-2]
    D --> S[Workspace records]
    D --> F[Private patch files]
    A --> U[Staff sessions and workspaces]
    U --> S
    S --> SQL[MySQL 8.4]
    S --> L[SQLite local mode]
    DB[DBeaver database client] --> SQL
    B --> H[Guest IndexedDB history]
```

The frontend uses HTML, CSS and JavaScript. FastAPI serves the API and UI. PyTorch, TorchVision and timm provide inference. Rasterio, Pillow, pyproj and Shapely handle imagery and geometry. SciPy supports geographic splitting and ReportLab generates PDFs.

The academic demonstration uses MySQL 8.4 for staff accounts, saved analyses and Dataset Studio records. The browser and MySQL Windows launcher use the same local FastAPI service. DBeaver connects independently to MySQL so the presenters can inspect tables such as `jobs` and `patches`. A fresh checkout can also run a local SQLite workspace for evaluation. [MySQL and Windows launcher setup](INSTALLATION.md#mysql-backed-workspace)

## Run locally on Windows

1. Install Python 3.13 x64, Git and Git LFS. In a clone, run `git lfs install` and `git lfs pull` to fetch missing model files.
2. Run `.\Start-TerraScope.bat` and open [TerraScope on port 8000](http://127.0.0.1:8000/).
3. Choose **Continue as Guest** or create the first administrator as shown in [Installation](INSTALLATION.md). A fresh setup starts with empty account and Dataset Studio stores.
4. In **Satellite Analysis**, choose **Use Sample** or upload an image, select **Philippine ConvNeXt-Tiny**, and run the analysis. Select a patch to inspect its class and confidence. Open **Explainable AI** for a heatmap or **Export Result** for a report.
5. In **Dataset Studio**, authorized users can collect patches, generate suggestions and confirm labels. Administrators can manage shared imports, geographic splits, remapping and official exports. Live imagery acquisition requires your own authorized Earth Engine project.

[Installation](INSTALLATION.md) · [User Guide](USER_GUIDE.md) · [Technical Documentation](TECHNICAL_DOCUMENTATION.md) · [Research Files](research/README.md) · [Repository Readiness](REPOSITORY_READINESS_REPORT.md)

## Reading the results

The Philippine checkpoint achieved **98.68% accuracy** and **96.68% macro F1** on **756 held-out patches from eight geographic groups**. The 5,037 patches were split into 3,526 training, 755 validation, and 756 test images. The original EuroSAT ConvNeXt-Tiny reached **85.45%** on the same Philippine test set after eight-class probability remapping. Its **99.01%** EuroSAT score comes from the ten-class benchmark, whose audit found overlap between train and test footprints. See the [Philippine evaluation](results/philippines/final_evaluation.json), [per-class results](results/philippines/evaluation_details.json), and [EuroSAT geographic audit](results/calibration/eurosat_geography_audit.json).

Confidence is a model score for an individual prediction. Accuracy measures agreement with held-out labels. Gray cells have no land-cover prediction. Area estimates are based on patch footprints. Heatmaps show where the model responded. The evaluation covers the archived research data.

## Application screenshots

The screenshots were captured in a local demonstration. Dataset Studio shows a populated demonstration workspace.

![Executive dashboard](docs/screenshots/dashboard.png)

![Satellite Analysis with classified and excluded patches](docs/screenshots/classification.png)

![Dataset Studio review filters](docs/screenshots/review.png)

## Data and attribution

[EuroSAT RGB](https://zenodo.org/records/7711810) is available from Helber et al. Philippine sample patches contain modified Copernicus Sentinel data from the [Earth Engine catalog](https://developers.google.com/earth-engine/datasets/catalog/COPERNICUS_S2_SR_HARMONIZED). See the [project and third-party notices](NOTICE.md).
