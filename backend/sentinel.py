"""Acquire a training-scale Sentinel-2 RGB GeoTIFF for a map selection."""

import base64
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import os
from hashlib import sha256
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Query, Request
import numpy as np
from pydantic import BaseModel, Field
from pyproj import CRS, Transformer
from rasterio.io import MemoryFile
from rasterio.transform import Affine

from .config import SENTINEL_RGB_PATCH_PIXELS
from .staff_auth import optional_staff


router = APIRouter(prefix="/api/imagery", tags=["Satellite imagery"])
COLLECTION = "COPERNICUS/S2_SR_HARMONIZED"
RGB_BANDS = ["B4", "B3", "B2"]
SIZES = (64, 128, 256, 512)
PIXEL_METERS = 10
MAX_SCENE_CLOUD_PERCENT = 35
MAX_SCENES = 8
SCENE_SEARCH_SECONDS = 60
DN_STRETCH_MAX = 3200
SCENE_PROPERTIES = ["system:index", "system:time_start", "PRODUCT_ID", "MGRS_TILE", "CLOUDY_PIXEL_PERCENTAGE"]
_initialize_lock = Lock()
_active_project = None


@dataclass(frozen=True)
class Selection:
    size: int
    crs: CRS
    transform: Affine
    bounds: tuple[float, float, float, float]
    footprint: dict
    bbox: list


class SentinelRequest(BaseModel):
    latitude: float = Field(ge=-80, le=84)
    longitude: float = Field(ge=-180, le=180)
    size: int
    start_date: date
    end_date: date
    exclude_scene_id: str | None = Field(default=None, max_length=100)
    min_valid_patches: int = Field(default=0, ge=0, le=64)


def _selection(latitude: float, longitude: float, size: int) -> Selection:
    if size not in SIZES:
        raise HTTPException(422, "Choose a 64, 128, 256, or 512 pixel selection.")
    zone = min(60, int((longitude + 180) // 6) + 1)
    crs = CRS.from_epsg((32600 if latitude >= 0 else 32700) + zone)
    forward = Transformer.from_crs(4326, crs, always_xy=True)
    inverse = Transformer.from_crs(crs, 4326, always_xy=True)
    east, north = forward.transform(longitude, latitude)
    distance = size * PIXEL_METERS
    left = round((east - distance / 2) / PIXEL_METERS) * PIXEL_METERS
    top = round((north + distance / 2) / PIXEL_METERS) * PIXEL_METERS
    right, bottom = left + distance, top - distance
    corners = [inverse.transform(x, y) for x, y in ((left, top), (right, top), (right, bottom), (left, bottom))]
    longitude_values, latitude_values = zip(*corners)
    if max(longitude_values) - min(longitude_values) > 180:
        raise HTTPException(422, "Move the selection away from the international date line.")
    return Selection(
        size, crs, Affine(PIXEL_METERS, 0, left, 0, -PIXEL_METERS, top),
        (left, bottom, right, top),
        {"type": "Polygon", "coordinates": [[*corners, corners[0]]]},
        [min(longitude_values), min(latitude_values), max(longitude_values), max(latitude_values)],
    )


@router.get("/selection")
def selection(
    latitude: float = Query(ge=-80, le=84),
    longitude: float = Query(ge=-180, le=180),
    size: int = Query(),
):
    area = _selection(latitude, longitude, size)
    return {"footprint": area.footprint, "bbox": area.bbox, "crs": area.crs.to_string(), "ground_width_m": area.size * PIXEL_METERS}


def _earth_engine():
    global _active_project
    project = os.environ.get("TERRASCOPE_EE_PROJECT", "").strip()
    if not project:
        raise HTTPException(503, "Sentinel-2 retrieval needs an authorized Earth Engine project. Set TERRASCOPE_EE_PROJECT before starting TerraScope.")
    try:
        import ee
    except ImportError:
        raise HTTPException(503, "Install TerraScope's current requirements to enable Earth Engine retrieval.") from None
    with _initialize_lock:
        if _active_project != project:
            try:
                ee.Initialize(project=project)
                ee.data.setDeadline(30000)
                ee.data.setMaxRetries(0)
            except Exception as error:
                if "CERTIFICATE_VERIFY_FAILED" in str(error):
                    raise HTTPException(503, "TerraScope could not verify Google's HTTPS certificate. Check the certificate trust on this computer.") from None
                raise HTTPException(503, "Earth Engine initialization failed. Check the project's Earth Engine access and local Google credentials.") from None
            _active_project = project
    return ee


def _valid_patches(valid: np.ndarray, size: int) -> np.ndarray:
    patch_size = SENTINEL_RGB_PATCH_PIXELS
    grid_size = size // patch_size
    return valid.reshape(grid_size, patch_size, grid_size, patch_size).all(axis=(1, 3))


def _scene_quality(scl: np.ndarray, rgb_valid: np.ndarray) -> np.ndarray:
    missing = (scl == 0) | ~rgb_valid
    cloud_or_shadow = np.isin(scl, [3, 8, 9, 10])
    quality_excluded = ~np.isin(scl, [2, 4, 5, 6, 7])
    return np.select([missing, cloud_or_shadow, quality_excluded], [1, 2, 3], default=0).astype(np.uint8)


def _scene_patch_reasons(quality: np.ndarray) -> list[dict]:
    size = SENTINEL_RGB_PATCH_PIXELS
    keys = {1: "missing_source", 2: "cloud_or_shadow", 3: "other_quality"}
    return [{key: int((quality[y:y + size, x:x + size] == code).sum()) for code, key in keys.items()}
            for y in range(0, quality.shape[0], size) for x in range(0, quality.shape[1], size)]


def _request_pixels(
    ee, request: SentinelRequest, area: Selection, *, cloud_limit=MAX_SCENE_CLOUD_PERCENT,
    newest_first=False, requested_cells=None, analysis_quality=False,
) -> tuple[np.ndarray, np.ndarray, dict]:
    region = ee.Geometry.Rectangle(list(area.bounds), proj=area.crs.to_string(), geodesic=False)
    stop = (request.end_date + timedelta(days=1)).isoformat()
    scenes = (
        ee.ImageCollection(COLLECTION)
        .filterBounds(region)
        .filterDate(request.start_date.isoformat(), stop)
        .filter(ee.Filter.lte("CLOUDY_PIXEL_PERCENTAGE", cloud_limit))
    )
    if analysis_quality and request.exclude_scene_id:
        scenes = scenes.filter(ee.Filter.neq("system:index", request.exclude_scene_id))
    scenes = (scenes.sort("system:time_start", False) if newest_first else scenes.sort("CLOUDY_PIXEL_PERCENTAGE")).limit(MAX_SCENES)
    candidate_scenes = scenes.toList(MAX_SCENES).map(
        lambda scene: ee.Image(scene).toDictionary(SCENE_PROPERTIES)
    ).getInfo()
    if not candidate_scenes:
        raise HTTPException(404, "No Sentinel-2 scenes with acceptable scene cloud cover overlap this area and date range. Try a different date range.")
    grid = {
        "dimensions": {"width": area.size, "height": area.size},
        "affineTransform": {
            "scaleX": area.transform.a, "translateX": area.transform.c,
            "scaleY": area.transform.e, "translateY": area.transform.f,
        },
        "crsCode": area.crs.to_string(),
    }
    bands = [*RGB_BANDS, "SCL"]
    output_bands = [*bands, "RGB_VALID"] if analysis_quality else bands
    best = None
    best_count = -1 if requested_cells is not None else 0
    best_valid_pixels = 0
    if analysis_quality:
        best_count = request.min_valid_patches if request.exclude_scene_id else -1
    deadline = monotonic() + SCENE_SEARCH_SECONDS
    for scene in candidate_scenes:
        if monotonic() >= deadline:
            break
        scene_id = scene["system:index"]
        source = ee.Image(f"{COLLECTION}/{scene_id}")
        expression = source.select(bands)
        if analysis_quality:
            rgb_valid = source.select(RGB_BANDS).mask().reduce(ee.Reducer.min()).rename("RGB_VALID")
            expression = expression.addBands(rgb_valid)
        expression = expression.unmask(0, sameFootprint=False).toUint16()
        pixels = ee.data.computePixels({
            "expression": expression, "fileFormat": "NUMPY_NDARRAY", "grid": grid,
            "bandIds": output_bands,
        })
        if pixels.shape != (area.size, area.size) or not set(output_bands).issubset(pixels.dtype.names or ()):
            raise HTTPException(502, "Earth Engine returned an unexpected image grid.")
        dn = np.stack([pixels[band] for band in RGB_BANDS])
        if analysis_quality:
            quality = _scene_quality(pixels["SCL"], pixels["RGB_VALID"] > 0)
            valid = quality == 0
        else:
            # Preserve the existing dataset collection rules.
            valid = np.isin(pixels["SCL"], [2, 4, 5, 6, 7]) & (dn > 0).any(axis=0)
        patches = _valid_patches(valid, area.size)
        if requested_cells is not None:
            patches = np.asarray([patches[row, column] for row, column in requested_cells])
        count = int(patches.sum())
        valid_pixels = int(valid.sum()) if analysis_quality else 0
        if count > best_count or (analysis_quality and best is not None and count == best_count and valid_pixels > best_valid_pixels):
            if analysis_quality:
                scene["patch_quality"] = _scene_patch_reasons(quality)
            best = (dn, valid, scene)
            best_count = count
            best_valid_pixels = valid_pixels
        if count == patches.size:
            break
    if best is None:
        if analysis_quality and request.exclude_scene_id:
            raise HTTPException(422, "No alternative with more valid patches was found in the checked Sentinel-2 scenes. Try a wider date range.")
        raise HTTPException(422, "No complete cloud-free 64 × 64 patch is available in the checked Sentinel-2 scenes. Try different dates or move the selection.")
    dn, valid, scene = best
    # PH60 and PHRH training patches use this linear display stretch and uint8 truncation.
    rgb = np.clip(dn.astype("float32") / DN_STRETCH_MAX * 255, 0, 255).astype("uint8")
    return rgb, valid, scene


def _geotiff(area: Selection, rgb: np.ndarray, valid: np.ndarray, patch_quality: list[dict] | None = None) -> bytes:
    with MemoryFile() as file:
        with file.open(
            driver="GTiff", height=area.size, width=area.size, count=3,
            dtype="uint8", crs=area.crs, transform=area.transform, compress="deflate",
        ) as dataset:
            dataset.write(rgb)
            dataset.write_mask(valid.astype("uint8") * 255)
            if patch_quality is not None:
                dataset.update_tags(TIFFTAG_IMAGEDESCRIPTION=json.dumps({"terrascope_sentinel_quality_v1": patch_quality}, separators=(",", ":")))
            for index, band in enumerate(RGB_BANDS, start=1):
                dataset.set_band_description(index, band)
        return file.read()


@router.post("/sentinel")
def sentinel(request: SentinelRequest, http: Request, actor=Depends(optional_staff)):
    area = _selection(request.latitude, request.longitude, request.size)
    if request.end_date < request.start_date or request.end_date > datetime.now(timezone.utc).date():
        raise HTTPException(422, "Choose an ordered date range that ends today or earlier.")
    if (request.end_date - request.start_date).days > 366:
        raise HTTPException(422, "Use a date range of one year or less.")
    ee = _earth_engine()
    try:
        rgb, valid, scene = _request_pixels(ee, request, area, analysis_quality=True)
    except HTTPException:
        raise
    except Exception as error:
        raw = str(error).lower()
        if any(phrase in raw for phrase in ("quota", "rate limit", "too many requests")):
            raise HTTPException(429, "Earth Engine is limiting requests. Try again later.") from None
        if any(phrase in raw for phrase in ("permission", "authenticate", "credential", "access denied", "forbidden")):
            raise HTTPException(503, "Earth Engine rejected the project or credentials. Check the local Earth Engine setup.") from None
        raise HTTPException(502, "Earth Engine could not retrieve the selected imagery. Try again or adjust the date range.") from None
    acquired_at = datetime.fromtimestamp(scene["system:time_start"] / 1000, timezone.utc)
    valid_patches = _valid_patches(valid, area.size)
    content = _geotiff(area, rgb, valid, scene["patch_quality"])
    provenance = {
        "collection": COLLECTION, "bands": RGB_BANDS, "composite": "Single Sentinel-2 acquisition",
        "scene_count": 1, "scene_id": scene["system:index"], "product_id": scene.get("PRODUCT_ID"),
        "acquired_at": acquired_at.isoformat(),
        "scene_date_min": acquired_at.date().isoformat(),
        "scene_date_max": acquired_at.date().isoformat(),
        "requested_start_date": request.start_date.isoformat(), "requested_end_date": request.end_date.isoformat(),
        "width": area.size, "height": area.size, "source_pixel_m": PIXEL_METERS,
        "crs": area.crs.to_string(), "transform": list(area.transform)[:6],
        "bbox": area.bbox, "footprint": area.footprint,
        "clear_pixel_fraction": float(valid.mean()), "valid_patches": int(valid_patches.sum()),
    }
    recent = getattr(http.app.state, "recent_acquisitions", None)
    if actor and recent is not None:
        recent.put((actor["id"], sha256(content).hexdigest()), provenance)
    return {"image_base64": base64.b64encode(content).decode("ascii"), "provenance": provenance}
