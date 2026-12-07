# User Guide

## Login and roles

- **Guest** can analyze images, use the map and public model and dataset pages, and save analysis history in the current browser.
- **Researcher** requests access from the login page and signs in after approval. Approved accounts have independent analysis history, geographic annotations, notifications, and Dataset Studio contributions.
- **Administrator** manages accounts, reviews applications, monitors contributions, and manages shared imports, official geographic splits, class mappings and dataset exports.

Use **Forgot password?** with a reset code issued by the administrator.

## Satellite Analysis

1. Choose **Use Sample**, upload a JPG, PNG or GeoTIFF, or choose **Analyze This Location** with Earth Engine configured.
2. Select a model and run analysis. The app determines single- or multi-patch mode.
3. Select a classified patch to inspect its label and confidence. Use the class filter and opacity controls to inspect the grid. Gray cells are excluded. Select one for its mask or exclusion reason.
4. Use **Export Result** for JSON, PDF, or GeoJSON when geographic metadata are available. A generated explanation can be included in the PDF.

## Grad-CAM and Layer-CAM

Open **Explainable AI** with the Philippine ConvNeXt-Tiny selected. Request one patch, a selected predicted class, or the whole valid image. Select the feature layer and method, then compare **Original**, **Heatmap**, and **Overlay**. Long jobs show progress and can be canceled. Download completed heatmaps as PNG. Heatmaps indicate spatial model evidence and are normalized by patch. This limits comparisons between patches and prevents interpreting the colors as mapped class boundaries.

## Maps, results and history

- **Geospatial Explorer** maps saved analyses that have coordinates. Toggle patch boundaries and class filters. Staff can also save personal places and annotations.
- **Model Comparison** presents recorded evaluation results, confusion matrices, and per-class scores where available. Compare models using the same test set and taxonomy.
- **Analysis History** opens or exports saved records and supports selected deletion. Guest history lives in the browser. Staff history lives in the account workspace. Tab-only results are temporary.
- **Dataset Explorer** provides class examples and the EuroSAT and Philippine dataset summaries.

## Dataset Studio

1. Set the area, preview the grid and choose an acquisition date range in **Automated Batch Collector**. Monitor progress below the map and in Collection History.
2. Run **AI-Assisted Labeling** for suggestions. In **Interactive Review Studio**, choose a primary label and confirm it. Flag ambiguous patches or reject unsuitable imagery.
3. Use **Offline Review** to export Word batches. Preview the completed import before confirming decisions.
4. Browse reviewed and pending patches in **Dataset Library**. Researchers can submit authorized contributions. Administrators use **Class Remapping**, **Geographic Split**, and **Export Center** for official preparation. Dataset preparation and model training are separate workflows.

## Inspect collection history in DBeaver

1. Start TerraScope with the [MySQL workspace configured](INSTALLATION.md#mysql-backed-workspace).
2. In DBeaver, open the MySQL connection for the same server and port. In **Database Navigator**, expand **Databases**, the studio schema (for example `terrascope_studio`), and **Tables**.
3. Open `jobs` and select its **Data** tab. Filter for `kind = 'collection'` and compare the name and status with **Dataset Studio → Collection History**. Open `patches` to inspect stored patch metadata and review status.

For an academic demonstration, show collection data and use the application to make changes. MySQL stores the records and DBeaver displays them. [DBeaver table and data navigation](https://dbeaver.com/docs/dbeaver/Basic-operations/).

## Profile settings

Edit your display name or photo, change your password, and inspect your account information and contributions. Use the top navigation for account and theme controls. Sign out when you finish on a shared computer.
