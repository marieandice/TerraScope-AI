"""Plan meter-aligned Philippine patch grids and Sentinel-2 request blocks."""

from functools import lru_cache
import json
import math

from pyproj import CRS, Geod, Transformer
from rasterio.transform import Affine

from .sentinel import PIXEL_METERS, Selection
from .studio_store import StudioError

PATCH_METERS = 640
BLOCK_CELLS = 8
GEOD = Geod(ellps="WGS84")
BOUNDED_PATCHES = """patch_id IN (SELECT patch_id FROM patch_locations JOIN patch_location_keys ON patch_row=id
 WHERE east>=? AND west<=? AND north>=? AND south<=?)
 AND longitude BETWEEN ? AND ? AND latitude BETWEEN ? AND ?"""


@lru_cache(maxsize=12)
def geographic_transformer(epsg):
    return Transformer.from_crs(epsg, 4326, always_xy=True)


@lru_cache(maxsize=12)
def projected_crs(epsg):
    return CRS.from_epsg(epsg)


@lru_cache(maxsize=12)
def to_projected(epsg):
    return Transformer.from_crs(4326, epsg, always_xy=True)


def selection_at(epsg, left, top, size):
    crs = projected_crs(epsg)
    invert = geographic_transformer(epsg)
    span = size * PIXEL_METERS
    right, bottom = left + span, top - span
    corners = [invert.transform(x, y) for x, y in ((left, top), (right, top), (right, bottom), (left, bottom))]
    longitude, latitude = zip(*corners)
    footprint = {"type": "Polygon", "coordinates": [[*corners, corners[0]]]}
    bounds = [min(longitude), min(latitude), max(longitude), max(latitude)]
    return Selection(size, crs, Affine(PIXEL_METERS, 0, left, 0, -PIXEL_METERS, top), (left, bottom, right, top), footprint, bounds)


def build_plan(options, *, diversify=False):
    try:
        from shapely import transform
        from shapely.geometry import box, shape
        from shapely.errors import GEOSException
    except ImportError as error:
        raise StudioError("Install the Dataset Studio dependencies from requirements-studio.txt.") from error

    limit = options.max_patches
    blocks = {}
    known = set()
    stride = math.ceil(options.spacing_m / PATCH_METERS)
    for feature_index, feature in enumerate(options.areas):
        if len(known) >= limit:
            break
        feature_limit = min(limit,len(known)+max(1,math.ceil((limit-len(known))/(len(options.areas)-feature_index)))) if diversify else limit
        try:
            source = shape(feature.geometry)
        except (AttributeError, GEOSException, KeyError, TypeError, ValueError) as error:
            raise StudioError("Use a valid GeoJSON point, line or polygon.") from error
        if source.is_empty or not source.is_valid or source.geom_type not in {"Point", "LineString", "MultiLineString", "Polygon", "MultiPolygon"}:
            raise StudioError("Use a nonempty point, corridor or polygon without self-intersections.")
        west, south, east, north = source.bounds
        if not (115 <= west <= east <= 128 and 4 <= south <= north <= 23):
            raise StudioError("All coordinates must be within the Philippine collection bounds.")
        if east - west > 3 or north - south > 3:
            raise StudioError("Divide areas spanning more than three degrees into smaller adjoining selections.")
        centroid = source.centroid
        epsg = 32601 + int((centroid.x + 180) // 6)
        forward = to_projected(epsg)
        inverse = geographic_transformer(epsg)
        geometry = transform(source, forward.transform, interleaved=False)
        is_point = geometry.geom_type == "Point"
        is_line = geometry.geom_type in {"LineString", "MultiLineString"}
        if is_point:
            anchor_x = round((geometry.x - ((options.columns - 1) * stride + 1) * PATCH_METERS / 2) / 10) * 10
            anchor_y = round((geometry.y + ((options.rows - 1) * stride + 1) * PATCH_METERS / 2) / 10) * 10
            column_count, row_count = options.columns, options.rows
        else:
            area = geometry.buffer(options.corridor_width_m / 2) if is_line else geometry
            left, bottom, right, top = area.bounds
            anchor_x = math.floor(left / PATCH_METERS) * PATCH_METERS
            anchor_y = math.ceil(top / PATCH_METERS) * PATCH_METERS
            column_count = math.ceil((right - anchor_x) / PATCH_METERS)
            row_count = math.ceil((anchor_y - bottom) / PATCH_METERS)
            if column_count * row_count > 250000:
                raise StudioError("This geometry covers too many grid cells. Break it into smaller areas.")
        candidates = []
        for row in range(0, row_count * stride if is_point else row_count, stride):
            for column in range(0, column_count * stride if is_point else column_count, stride):
                left = anchor_x + column * PATCH_METERS
                top = anchor_y - row * PATCH_METERS
                if not is_point:
                    cell = box(left, top - PATCH_METERS, left + PATCH_METERS, top)
                if is_line:
                    crossing = geometry.intersection(cell).length
                    if not area.intersects(cell) or not (crossing or area.covers(cell.centroid)):
                        continue
                    rank = -crossing
                elif not is_point:
                    fraction = area.intersection(cell).area / (PATCH_METERS ** 2)
                    if fraction < options.minimum_coverage:
                        continue
                    rank = -fraction
                else:
                    rank = 0
                candidates.append((rank, row, column, left, top))
        if is_line:
            candidates.sort()
        elif is_point and len(candidates) > feature_limit - len(known):
            half_patch = PATCH_METERS / 2
            candidates.sort(key=lambda cell: (
                (cell[3] + half_patch - geometry.x) ** 2 + (cell[4] - half_patch - geometry.y) ** 2
            ))
        for _, row, column, left, top in candidates:
            key = f"{epsg}_{left}_{top}"
            if key in known:
                continue
            known.add(key)
            patch_area = selection_at(epsg, left, top, 64)
            longitude, latitude = inverse.transform(left + 320, top - 320)
            patch = {"key": key, "footprint": patch_area.footprint, "bounds": patch_area.bbox,
                     "latitude": latitude, "longitude": longitude, "candidate_label": feature.candidate_label or options.candidate_label,
                     "region": feature.region or "", "reference": feature.reference or "", "left": left, "top": top}
            bucket = (epsg, anchor_x, anchor_y, column // BLOCK_CELLS, row // BLOCK_CELLS)
            blocks.setdefault(bucket, []).append(patch)
            if len(known) >= feature_limit:
                break
    result = []
    for (epsg, *_), patches in blocks.items():
        left = min(patch["left"] for patch in patches)
        top = max(patch["top"] for patch in patches)
        width = max(patch["left"] - left for patch in patches) // PATCH_METERS + 1
        height = max(top - patch["top"] for patch in patches) // PATCH_METERS + 1
        cells = 1 << (max(width, height) - 1).bit_length()
        for patch in patches:
            patch["column"] = (patch.pop("left") - left) // PATCH_METERS
            patch["row"] = (top - patch.pop("top")) // PATCH_METERS
        result.append({"epsg": epsg, "left": left, "top": top, "size": cells * 64, "patches": patches})
    if not result:
        raise StudioError("The selected area contains no complete patches at this coverage threshold. Enlarge it or lower polygon coverage.")
    return result


def geographic_duplicate(db, patch, max_overlap, sensitivity, perceptual):
    from shapely import transform
    from shapely.geometry import shape
    lat, lon = patch["latitude"], patch["longitude"]
    bounds = (lon - .016, lon + .016, lat - .016, lat + .016)
    rows = db.execute("SELECT patch_id,latitude,longitude,footprint,perceptual_hash FROM patches WHERE " +
                      BOUNDED_PATCHES + " ORDER BY latitude,longitude", (*bounds, *bounds))
    projection = to_projected(32601 + int((lon + 180) // 6))
    target = None
    for row in rows:
        distance = GEOD.inv(lon, lat, row["longitude"], row["latitude"])[2]
        if distance < 915 and row["footprint"] not in (None, "null"):
            if target is None:
                target = transform(shape(patch["footprint"]), projection.transform, interleaved=False)
            other = transform(shape(json.loads(row["footprint"])), projection.transform, interleaved=False)
            fraction = target.intersection(other).area / min(target.area, other.area)
            if fraction > max_overlap + 1e-6 or fraction >= .999:
                return f"Footprint overlaps {row['patch_id']} by {fraction:.1%}."
        difference = (int(perceptual, 16) ^ int(row["perceptual_hash"], 16)).bit_count()
        if sensitivity and distance < 1280 and difference <= sensitivity:
            return f"Near-duplicate RGB pattern of nearby patch {row['patch_id']} (distance {distance:.0f} m)."
    return None
