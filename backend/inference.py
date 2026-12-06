import base64
import io
import json
import math
import warnings
from statistics import fmean, median, pstdev
from time import perf_counter

import torch
import numpy as np
from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError
from pyproj import CRS, Geod, Transformer
from pyproj.exceptions import ProjError
from rasterio.errors import RasterioError
from rasterio.enums import MaskFlags
from rasterio.io import MemoryFile

from .config import (
    EUROSAT_PATCH_GROUND_M,
    MAX_IMAGE_PIXELS,
    MAX_MULTIPATCH_TILES,
    PATCH_UNCERTAINTY_THRESHOLD,
    SENTINEL_RGB_PATCH_PIXELS,
)
from .model_loader import Classifier, Ensemble


NODATA_COLOR = "#4B5563"
CLASS_COLORS = {
    "Cropland": "#ffe542", "Grassland": "#b9f3a0",
    "AnnualCrop": "#ffe542", "Forest": "#31e872", "HerbaceousVegetation": "#b9f3a0",
    "Highway": "#b5cddf", "Industrial": "#bc7bff", "Pasture": "#e9cc8f",
    "PermanentCrop": "#a7f43d", "Residential": "#ff6073", "River": "#169df8",
    "SeaLake": "#1ce9f9",
}
def _geotiff_metadata(contents: bytes, has_alpha: bool = False) -> tuple[dict, np.ndarray | None]:
    unavailable = {
        "available": False,
        "scale_available": False,
        "coordinates_available": False,
        "status": "Automatic location unavailable: this TIFF has no valid CRS and affine georeferencing.",
        "gsd_x_m": None,
        "gsd_y_m": None,
        "pixel_area_m2": None,
        "crs_code": None,
        "source_crs": None,
        "affine": None,
        "native_bounds": None,
        "bounds": None,
        "center_latitude": None,
        "center_longitude": None,
        "footprint": None,
    }
    valid_mask = None
    reading_mask = False
    try:
        with MemoryFile(contents) as memory_file:
            with memory_file.open() as dataset:
                crs = dataset.crs
                transform = dataset.transform
                bounds = dataset.bounds
                resolution = dataset.res
                width, height = dataset.width, dataset.height
                # Treat a pixel as usable only when every source RGB band is valid.
                rgb_band_indices = [
                    band for band, color in enumerate(dataset.colorinterp, start=1)
                    if color.name in {"red", "green", "blue"}
                ]
                if not rgb_band_indices:
                    rgb_band_indices = list(range(1, min(3, dataset.count) + 1))
                masked_bands = [band for band in rgb_band_indices if MaskFlags.all_valid not in dataset.mask_flag_enums[band - 1]
                                and not (has_alpha and MaskFlags.alpha in dataset.mask_flag_enums[band - 1])]
                if masked_bands:
                    reading_mask = True
                    valid = np.ones((height, width), dtype=bool)
                    for band in masked_bands:
                        valid &= dataset.read_masks(band) != 0
                    if not valid.all():
                        valid_mask = valid
                    reading_mask = False
                result = {
                    **unavailable,
                    "width": width,
                    "height": height,
                    "native_resolution": [abs(float(resolution[0])), abs(float(resolution[1]))],
                    "native_bounds": {key: float(getattr(bounds, key)) for key in ("left", "bottom", "right", "top")},
                    "affine": [float(value) for value in (transform.a, transform.b, transform.c, transform.d, transform.e, transform.f)],
                }
                if valid_mask is not None:
                    # GeoTIFF masks indicate validity. TerraScope acquisitions can also document the SCL reason.
                    try:
                        quality = json.loads(dataset.tags().get("TIFFTAG_IMAGEDESCRIPTION", "null"))
                        if isinstance(quality, dict) and isinstance(quality.get("terrascope_sentinel_quality_v1"), list):
                            result["sentinel_quality"] = quality["terrascope_sentinel_quality_v1"]
                    except (ValueError, RecursionError):
                        pass
                if crs is None:
                    result["status"] = "Automatic location unavailable: the GeoTIFF does not contain a CRS."
                    return result, valid_mask
                if transform.is_identity or not all(math.isfinite(value) for value in result["affine"]):
                    result["status"] = "Automatic location unavailable: the GeoTIFF affine transform is missing or invalid."
                    return result, valid_mask
                if abs(transform.a * transform.e - transform.b * transform.d) <= 1e-18:
                    result["status"] = "Automatic location unavailable: the GeoTIFF affine transform is invalid."
                    return result, valid_mask

                source_crs = CRS.from_user_input(crs)
                transformer = Transformer.from_crs(source_crs, CRS.from_epsg(4326), always_xy=True)
                geod = CRS.from_epsg(4326).get_geod()

                def to_geographic(column: float, row: float) -> tuple[float, float]:
                    x, y = transform * (column, row)
                    longitude, latitude = transformer.transform(x, y)
                    return float(longitude), float(latitude)

                center = to_geographic(width / 2, height / 2)
                # Densified perimeter follows rotated affine edges through the CRS transform.
                steps = 16
                perimeter_pixels = (
                    [(width * step / steps, 0) for step in range(steps)]
                    + [(width, height * step / steps) for step in range(steps)]
                    + [(width * (steps - step) / steps, height) for step in range(steps)]
                    + [(0, height * (steps - step) / steps) for step in range(steps)]
                )
                perimeter = [to_geographic(column, row) for column, row in perimeter_pixels]
                if not all(math.isfinite(value) for point in [center, *perimeter] for value in point):
                    result["status"] = "Automatic location unavailable: coordinate transformation returned invalid values."
                    return result, valid_mask
                if any(abs(longitude) > 180 or abs(latitude) > 90 for longitude, latitude in [center, *perimeter]):
                    result["status"] = "Automatic location unavailable: transformed coordinates are outside valid WGS84 bounds."
                    return result, valid_mask

                ring = [[longitude, latitude] for longitude, latitude in perimeter]
                ring.append(ring[0].copy())
                geographic_bounds = {
                    "west": min(point[0] for point in perimeter),
                    "south": min(point[1] for point in perimeter),
                    "east": max(point[0] for point in perimeter),
                    "north": max(point[1] for point in perimeter),
                }
                footprint_area_m2 = abs(geod.polygon_area_perimeter(
                    [point[0] for point in perimeter], [point[1] for point in perimeter]
                )[0])
                affine = dataset.transform
                center_x, center_y = to_geographic(width / 2, height / 2)
                pixel_x = to_geographic(width / 2 + 1, height / 2)
                pixel_y = to_geographic(width / 2, height / 2 + 1)
                gsd_x = geod.inv(center_x, center_y, pixel_x[0], pixel_x[1])[2]
                gsd_y = geod.inv(center_x, center_y, pixel_y[0], pixel_y[1])[2]
                if source_crs.is_projected and source_crs.axis_info:
                    unit_to_m = float(source_crs.axis_info[0].unit_conversion_factor)
                    gsd_x = math.hypot(affine.a, affine.d) * unit_to_m
                    gsd_y = math.hypot(affine.b, affine.e) * unit_to_m

                scale_available = all(math.isfinite(value) and value > 0 for value in (gsd_x, gsd_y))
                coordinates_available = True
                result.update({
                    "available": scale_available and math.isfinite(footprint_area_m2) and footprint_area_m2 > 0,
                    "scale_available": scale_available,
                    "coordinates_available": coordinates_available,
                    "status": "Location detected from GeoTIFF.",
                    "gsd_x_m": float(gsd_x) if scale_available else None,
                    "gsd_y_m": float(gsd_y) if scale_available else None,
                    "pixel_area_m2": float(footprint_area_m2 / (width * height)) if footprint_area_m2 > 0 else None,
                    "crs_code": source_crs.to_epsg(),
                    "source_crs": source_crs.to_string(),
                    "center_latitude": center[1],
                    "center_longitude": center[0],
                    "bounds": geographic_bounds,
                    "footprint": {"type": "Polygon", "coordinates": [ring]},
                    "footprint_area_m2": float(footprint_area_m2) if math.isfinite(footprint_area_m2) else None,
                    "source": "Rasterio GeoTIFF metadata transformed to WGS84",
                })
                return result, valid_mask
    except (RasterioError, OSError, ValueError, TypeError, ProjError) as error:
        if reading_mask:
            raise ValueError("The GeoTIFF validity mask could not be read. Re-export the image with a readable mask.") from error
        return {**unavailable, "status": "Automatic location unavailable: this TIFF's CRS or georeferencing could not be read safely."}, valid_mask


def decode_image_with_metadata(contents: bytes) -> tuple[Image.Image, dict]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(contents)) as source:
                if source.format not in {"JPEG", "PNG", "TIFF"}:
                    raise ValueError("Choose a JPG, PNG, or TIFF image.")
                source.seek(0)
                if source.width * source.height > MAX_IMAGE_PIXELS:
                    raise ValueError(f"Images must be at most {MAX_IMAGE_PIXELS // 1_000_000} megapixels.")
                if source.mode in {"I", "F", "I;16", "I;16B", "I;16L"}:
                    raise ValueError("Use an 8-bit RGB or grayscale image. Convert high-bit-depth imagery to an RGB composite first.")
                georeferencing = {
                    "available": False,
                    "scale_available": False,
                    "coordinates_available": False,
                    "status": "This image format has no embedded GeoTIFF location metadata.",
                    "gsd_x_m": None,
                    "gsd_y_m": None,
                    "pixel_area_m2": None,
                    "crs_code": None,
                    "source_crs": None,
                    "affine": None,
                    "bounds": None,
                    "center_latitude": None,
                    "center_longitude": None,
                    "footprint": None,
                }
                # Keep TIFF pixels in their raster order so pixel coordinates stay aligned
                # with GeoTIFF tiepoints and transformation tags.
                oriented = source if source.format == "TIFF" else ImageOps.exif_transpose(source)
                image = oriented.convert("RGB")
                has_alpha = "A" in oriented.getbands() or "transparency" in oriented.info
                if source.format == "TIFF":
                    georeferencing, valid_mask = _geotiff_metadata(contents, has_alpha)
                else:
                    valid_mask = None
                if has_alpha:
                    alpha = oriented.convert("RGBA").getchannel("A")
                    if alpha.getextrema() != (255, 255):
                        image.info["terrascope_opaque_mask"] = np.asarray(alpha) == 255
                if valid_mask is not None:
                    image.info["terrascope_valid_mask"] = valid_mask
                image.load()
                return image, georeferencing
    except Image.DecompressionBombError as error:
        raise ValueError(f"Images must be at most {MAX_IMAGE_PIXELS // 1_000_000} megapixels.") from error
    except (UnidentifiedImageError, OSError, SyntaxError) as error:
        raise ValueError("The uploaded file could not be read as an image.") from error


def decode_image(contents: bytes) -> Image.Image:
    return decode_image_with_metadata(contents)[0]


def _data_url(image: Image.Image, format_name: str, quality: int = 87) -> str:
    output = io.BytesIO()
    options = {"quality": quality, "optimize": True} if format_name == "JPEG" else {"optimize": True}
    image.save(output, format=format_name, **options)
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    mime = "image/jpeg" if format_name == "JPEG" else "image/png"
    return f"data:{mime};base64,{encoded}"


def _preview(image: Image.Image, max_size: int = 1400) -> Image.Image:
    preview = image.copy()
    preview.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    return preview


def image_preview(contents: bytes) -> dict:
    image, georeferencing = decode_image_with_metadata(contents)
    return {
        "width": image.width,
        "height": image.height,
        "preview_data_url": _data_url(_preview(image), "JPEG"),
        "thumbnail_data_url": _data_url(_preview(image, 116), "JPEG", 78),
        "georeferencing": georeferencing,
        "patch_plan": _build_patch_plan(image, georeferencing)[0],
    }


@torch.inference_mode()
def classify(image: Image.Image, classifier: Classifier | Ensemble, device: torch.device) -> dict:
    started = perf_counter()
    scores, _ = _probability_batches(classifier, [image], device, None)
    prediction = _prediction_scores(classifier.class_names, scores[0])
    elapsed_ms = (perf_counter() - started) * 1000
    return {**prediction, "inference_ms": round(elapsed_ms, 1)}


def _rank_probabilities(class_names: tuple[str, ...], scores: list[float]) -> list[dict]:
    return sorted(
        ({"class_name": name, "confidence": score} for name, score in zip(class_names, scores)),
        key=lambda item: item["confidence"],
        reverse=True,
    )


def _probability_batches(classifier, images, device, temperature):
    if temperature is None:
        return classifier.probabilities_batch(images, device).detach().cpu().tolist(), None
    logits = classifier.logits_batch(images, device)
    original = logits.softmax(dim=1)
    calibrated = (logits.to(torch.float64) / temperature).softmax(dim=1)
    return original.cpu().tolist(), calibrated.cpu().tolist()


def _prediction_scores(class_names, scores, calibrated_scores=None):
    probabilities = _rank_probabilities(class_names, scores)
    best = probabilities[0]
    predicted_class = best["class_name"]
    confidence = best["confidence"]
    prediction = {
        "predicted_class": predicted_class,
        "confidence": confidence,
        "original_confidence": confidence,
        "probabilities": probabilities,
    }
    if calibrated_scores is not None:
        prediction["calibrated_confidence"] = calibrated_scores[class_names.index(predicted_class)]
        prediction["calibrated_probabilities"] = _rank_probabilities(class_names, calibrated_scores)
    return prediction


def _build_patch_plan(
    image: Image.Image, georeferencing: dict, patch_ground_width_m: int = EUROSAT_PATCH_GROUND_M,
) -> tuple[dict, list[dict]]:
    single_patch = image.size == (SENTINEL_RGB_PATCH_PIXELS, SENTINEL_RGB_PATCH_PIXELS)
    scale_available = georeferencing.get("scale_available", False)
    gsd_x, gsd_y = georeferencing.get("gsd_x_m"), georeferencing.get("gsd_y_m")
    nominal_resolution = scale_available and all(
        math.isclose(gsd, 10.0, rel_tol=0.005) for gsd in (gsd_x, gsd_y)
    )
    patch_width = patch_height = SENTINEL_RGB_PATCH_PIXELS
    if scale_available and not single_patch and not (
        nominal_resolution and patch_ground_width_m == EUROSAT_PATCH_GROUND_M
    ):
        patch_width = max(1, round(patch_ground_width_m / gsd_x))
        patch_height = max(1, round(patch_ground_width_m / gsd_y))

    patch_ground_size = None
    if scale_available:
        patch_ground_size = {"width": patch_width * gsd_x, "height": patch_height * gsd_y}
        scale_note = (
            f"GeoTIFF resolution {gsd_x:.3g} × {gsd_y:.3g} m/pixel. "
            f"Each patch spans approximately {patch_ground_size['width']:.4g} × {patch_ground_size['height']:.4g} m."
        )
        if single_patch and not nominal_resolution:
            scale_note += " The uploaded 64 × 64 patch has a different ground footprint from the model’s training imagery."
    else:
        scale_note = "The image has no usable ground resolution. The patch grid uses 64 × 64 source pixels."

    columns, remaining_width = divmod(image.width, patch_width)
    rows, remaining_height = divmod(image.height, patch_height)
    candidate_count = rows * columns
    patch_pixels = patch_width * patch_height
    total_pixels = image.width * image.height
    omitted_edge_pixels = total_pixels - candidate_count * patch_pixels
    valid_mask = image.info.get("terrascope_valid_mask")
    opaque_mask = image.info.get("terrascope_opaque_mask")
    quality = georeferencing.get("sentinel_quality", []) if patch_width == patch_height == SENTINEL_RGB_PATCH_PIXELS else []
    validation_error = None
    patches = []
    excluded = []
    count = candidate_count
    if not candidate_count:
        validation_error = f"The image is too small for one complete {patch_width} × {patch_height} source-pixel patch."
    elif candidate_count > MAX_MULTIPATCH_TILES:
        validation_error = (
            f"The full grid has {candidate_count:,} patches. The limit is {MAX_MULTIPATCH_TILES:,}; "
            "crop the imagery into smaller scenes to keep the original pixel scale."
        )
        if valid_mask is not None or opaque_mask is not None:
            count = None
    else:
        for row in range(rows):
            for column in range(columns):
                x, y = column * patch_width, row * patch_height
                patch = {
                    "row": row, "column": column, "x": x, "y": y,
                    "width": patch_width, "height": patch_height,
                }
                area = np.s_[y:y + patch_height, x:x + patch_width]
                source_mask = valid_mask[area] if valid_mask is not None else None
                alpha = opaque_mask[area] if opaque_mask is not None else None
                missing = patch_pixels - int(source_mask.sum()) if source_mask is not None else 0
                transparent = (alpha.size - int(alpha.sum()) if source_mask is None else int((source_mask & ~alpha).sum())) if alpha is not None else 0
                invalid = missing + transparent
                if not invalid:
                    patches.append(patch)
                    continue
                reasons = {"source_mask": missing} if missing else {}
                position = row * columns + column
                if missing and len(quality) == candidate_count and isinstance(quality[position], dict):
                    supplied = quality[position]
                    counts = {key: supplied.get(key, 0) for key in ("missing_source", "cloud_or_shadow", "other_quality")}
                    if all(type(value) is int and value >= 0 for value in counts.values()) and sum(counts.values()) == missing:
                        reasons = {key: value for key, value in counts.items() if value}
                if transparent:
                    reasons["transparency"] = transparent
                excluded.append({**patch, "valid_pixels": patch_pixels - invalid, "invalid_pixels": invalid,
                                 "status": "fully_invalid" if invalid == patch_pixels else "partially_invalid", "reason_counts": reasons})
        count = len(patches)
        if not count:
            validation_error = "No complete patch passed the validity check. Inspect the excluded patches or try another image."

    covered_pixels = count * patch_pixels if count is not None else None
    return {
        "analysis_mode": "single_patch" if single_patch else "multi_patch",
        "width": image.width,
        "height": image.height,
        "grid_columns": columns,
        "grid_rows": rows,
        "patch_count": count,
        "candidate_patch_count": candidate_count,
        "patch_size_pixels": {"width": patch_width, "height": patch_height},
        "patch_ground_size_m": patch_ground_size,
        "omitted_right_pixels": remaining_width,
        "omitted_bottom_pixels": remaining_height,
        "omitted_edge_pixels": omitted_edge_pixels,
        "omitted_nodata_patches": candidate_count - count if count is not None else None,
        "excluded_patches": excluded,
        "covered_source_pixels": covered_pixels,
        "coverage_fraction": covered_pixels / total_pixels if covered_pixels is not None else None,
        "scale_note": scale_note,
        "validation_error": validation_error,
    }, patches


def _pixel_to_model(affine: tuple[float, ...], column: float, row: float) -> tuple[float, float]:
    a, b, c, d, e, f = affine
    return a * column + b * row + c, d * column + e * row + f


def _geographic_patch(patch: dict, georeferencing: dict, transformer: Transformer, geod: Geod) -> dict | None:
    affine = tuple(georeferencing["affine"])
    x, y, width, height = patch["x"], patch["y"], patch["width"], patch["height"]
    pixel_corners = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
    try:
        corners = [transformer.transform(*_pixel_to_model(affine, column, row)) for column, row in pixel_corners]
        center = transformer.transform(*_pixel_to_model(affine, x + width / 2, y + height / 2))
    except (ValueError, OverflowError, ProjError):
        return None
    if not all(math.isfinite(value) for point in [*corners, center] for value in point):
        return None
    if any(abs(longitude) > 180 or abs(latitude) > 90 for longitude, latitude in [*corners, center]):
        return None
    ring = [[longitude, latitude] for longitude, latitude in corners]
    ring.append(ring[0].copy())
    try:
        area_m2 = abs(geod.polygon_area_perimeter(
            [point[0] for point in corners], [point[1] for point in corners]
        )[0])
    except ProjError:
        area_m2 = None
    if area_m2 is not None and (not math.isfinite(area_m2) or area_m2 <= 0):
        area_m2 = None
    return {
        "geographic_center": {"latitude": center[1], "longitude": center[0]},
        "geographic_footprint": {"type": "Polygon", "coordinates": [ring]},
        "estimated_area_m2": area_m2,
    }


def _geographic_context(georeferencing: dict) -> tuple[Transformer | None, Geod | None]:
    if not georeferencing.get("coordinates_available"):
        return None, None
    try:
        source_crs = CRS.from_user_input(georeferencing["source_crs"])
        wgs84 = CRS.from_epsg(4326)
        return Transformer.from_crs(source_crs, wgs84, always_xy=True), wgs84.get_geod()
    except (ValueError, TypeError, ProjError):
        return None, None


def _grid_preview(image: Image.Image, patches: list[dict], max_size: int = 1400) -> Image.Image:
    base = _preview(image, max_size).convert("RGBA")
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    scale_x, scale_y = base.width / image.width, base.height / image.height
    line_width = max(1, round(min(base.size) / 800))
    for patch in patches:
        x, y, width, height = patch["x"], patch["y"], patch["width"], patch["height"]
        left, top = round(x * scale_x), round(y * scale_y)
        right = min(base.width - 1, max(left, round((x + width) * scale_x) - 1))
        bottom = min(base.height - 1, max(top, round((y + height) * scale_y) - 1))
        color = CLASS_COLORS.get(patch.get("predicted_class"), NODATA_COLOR)
        rgb = tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))
        if patch.get("status"):
            draw.rectangle((left, top, right, bottom), fill=(*rgb, 255))
        else:
            draw.rectangle((left, top, right, bottom), fill=(*rgb, 112), outline=(*rgb, 245), width=line_width)
        if patch.get("uncertain"):
            draw.rectangle((left, top, right, bottom), outline=(255, 218, 71, 255), width=max(2, line_width + 1))
            if right - left >= 28 and bottom - top >= 22:
                draw.text((left + 3, top + 2), "!", fill=(255, 245, 190, 255), stroke_width=1, stroke_fill=(4, 23, 34, 235))
    return Image.alpha_composite(base, overlay).convert("RGB")


def classify_automatic(
    image: Image.Image, classifier: Classifier | Ensemble, device: torch.device, georeferencing: dict,
    *, batch_size: int = 16,
) -> dict:
    layout = _build_patch_plan(image, georeferencing)
    plan, patches = layout
    if plan["validation_error"]:
        raise ValueError(plan["validation_error"])
    if plan["analysis_mode"] == "multi_patch":
        return classify_multi_patch(image, classifier, device, georeferencing, planned_layout=layout, batch_size=batch_size)

    result = classify(image, classifier, device)
    patch = patches[0]
    patch.update({key: value for key, value in result.items() if key != "inference_ms"})
    patch["uncertain"] = patch["confidence"] < PATCH_UNCERTAINTY_THRESHOLD
    transformer, geod = _geographic_context(georeferencing)
    if transformer and geod:
        patch.update(_geographic_patch(patch, georeferencing, transformer, geod) or {})
    return {
        **plan,
        **result,
        "georeferencing": georeferencing,
        "patch_plan": plan,
        "patches": patches,
        "uncertainty_threshold": PATCH_UNCERTAINTY_THRESHOLD,
        "uncertain_patch_count": int(patch["uncertain"]),
    }


@torch.inference_mode()
def classify_multi_patch(
    image: Image.Image,
    classifier: Classifier | Ensemble,
    device: torch.device,
    georeferencing: dict,
    patch_ground_width_m: int = EUROSAT_PATCH_GROUND_M,
    *,
    planned_layout: tuple[dict, list[dict]] | None = None,
    batch_size: int = 16,
) -> dict:
    plan, patches = planned_layout or _build_patch_plan(image, georeferencing, patch_ground_width_m)
    if plan["validation_error"]:
        raise ValueError(plan["validation_error"])
    class_pixels = {name: 0 for name in classifier.class_names}
    class_confidences = {name: [] for name in classifier.class_names}
    class_areas_m2 = {name: 0.0 for name in classifier.class_names}
    transformer, geod = _geographic_context(georeferencing)
    if transformer and geod:
        for excluded in plan["excluded_patches"]:
            geographic = _geographic_patch(excluded, georeferencing, transformer, geod)
            if geographic:
                excluded["geographic_footprint"] = geographic["geographic_footprint"]

    inference_started = perf_counter()
    for start in range(0, len(patches), batch_size):
        patch_batch = patches[start:start + batch_size]
        inputs = []
        for patch in patch_batch:
            x, y = patch["x"], patch["y"]
            inputs.append(image.crop((x, y, x + patch["width"], y + patch["height"])))
        scores, _ = _probability_batches(classifier, inputs, device, None)
        for patch, scores_for_patch in zip(patch_batch, scores):
            prediction = _prediction_scores(classifier.class_names, scores_for_patch)
            class_name, confidence = prediction["predicted_class"], prediction["confidence"]
            patch.update(prediction, uncertain=confidence < PATCH_UNCERTAINTY_THRESHOLD)
            area_pixels = patch["width"] * patch["height"]
            class_pixels[class_name] += area_pixels
            class_confidences[class_name].append(confidence)
            patch_area_m2 = None
            if transformer and geod:
                geographic = _geographic_patch(patch, georeferencing, transformer, geod)
                if geographic:
                    patch.update(geographic)
                    patch_area_m2 = geographic["estimated_area_m2"]
            if patch_area_m2 is None and georeferencing.get("pixel_area_m2"):
                patch_area_m2 = area_pixels * georeferencing["pixel_area_m2"]
            if patch_area_m2 is not None and math.isfinite(patch_area_m2) and patch_area_m2 > 0:
                patch["estimated_area_m2"] = patch_area_m2
                class_areas_m2[class_name] += patch_area_m2
    inference_ms = (perf_counter() - inference_started) * 1000

    excluded_nodata = plan["omitted_nodata_patches"]
    confidence_summary = _confidence_summary([patch["confidence"] for patch in patches], excluded_nodata)

    distribution = []
    total_ground_area_m2 = sum(class_areas_m2.values())
    area_available = total_ground_area_m2 > 0 and all(
        math.isfinite(patch.get("estimated_area_m2") or 0) and (patch.get("estimated_area_m2") or 0) > 0
        for patch in patches
    )
    for class_name, covered_pixels in class_pixels.items():
        if not covered_pixels:
            continue
        predicted_confidences = class_confidences[class_name]
        row = {
            "class_name": class_name,
            "patch_count": len(predicted_confidences),
            "mean_confidence": fmean(predicted_confidences),
        }
        if area_available:
            row["coverage_share"] = class_areas_m2[class_name] / total_ground_area_m2
            row["estimated_area_m2"] = class_areas_m2[class_name]
        else:
            row["coverage_share"] = covered_pixels / plan["covered_source_pixels"]
        distribution.append(row)
    distribution.sort(key=lambda item: item["coverage_share"], reverse=True)

    preview = _preview(image)
    grid_preview = _grid_preview(image, patches + plan["excluded_patches"])
    return {
        **plan,
        "analysis_mode": "multi_patch",
        "patch_plan": plan,
        "patch_ground_width_m": patch_ground_width_m if georeferencing.get("scale_available") else None,
        "georeferencing": georeferencing,
        "uncertainty_threshold": PATCH_UNCERTAINTY_THRESHOLD,
        "uncertain_patch_count": confidence_summary["low_confidence_count"],
        "confidence_summary": confidence_summary,
        "distribution_basis": (
            "Shares are weighted by each GeoTIFF patch's estimated geographic footprint; predictions label whole patches, not individual pixels."
            if area_available and transformer
            else "Shares are weighted by patch areas estimated from the GeoTIFF pixel scale; geographic patch locations are unavailable."
            if area_available
            else "Shares are weighted by each patch's source-pixel footprint; model probabilities are not added into area shares."
        ),
        "area_note": (
            "Patch centers and geographic footprints are transformed to WGS84 from the GeoTIFF CRS. Area values are geodesic patch estimates, not pixel-level segmentation."
            if area_available and transformer
            else "Physical patch areas are estimated from GeoTIFF pixel scale, but geographic coordinates are unavailable because the TIFF is missing a complete CRS or pixel transform."
            if area_available
            else "WGS84 patch centers and footprints are available, but physical area could not be calculated from the supplied metadata; shares use source-pixel footprints."
            if transformer
            else "Shares describe source-image pixel coverage only. PNGs and images without usable GeoTIFF scale/CRS have no geographic coordinates or physical-area measurements."
        ),
        "class_distribution": distribution,
        "dominant_class": distribution[0]["class_name"] if distribution else None,
        "patches": patches,
        "preview_data_url": _data_url(preview, "JPEG"),
        "classification_grid_data_url": _data_url(grid_preview, "JPEG"),
        "inference_ms": round(inference_ms, 1),
    }


def _confidence_summary(confidences: list[float], excluded_nodata: int) -> dict:
    total = len(confidences)
    low = sum(score < PATCH_UNCERTAINTY_THRESHOLD for score in confidences)
    return {
        "mean": fmean(confidences),
        "median": median(confidences),
        "highest": max(confidences),
        "lowest": min(confidences),
        "standard_deviation": pstdev(confidences),
        "threshold": PATCH_UNCERTAINTY_THRESHOLD,
        "meeting_threshold_count": total - low,
        "meeting_threshold_fraction": (total - low) / total,
        "low_confidence_count": low,
        "low_confidence_fraction": low / total,
        "valid_patch_count": total,
        "excluded_nodata_patches": excluded_nodata,
    }
