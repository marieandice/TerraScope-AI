"""Server ownership and provenance for completed staff analyses."""

import json
from collections import OrderedDict
from threading import Lock
from time import monotonic

from fastapi import HTTPException
from pydantic import BaseModel, Field


class AnalysisLocation(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    label: str = Field(default="", max_length=300)


class RecentAnalyses:
    """Keep unsaved output in memory, with a fixed age and byte budget."""

    def __init__(self, capacity=64 * 1024 * 1024, lifetime=3600):
        self.capacity = capacity
        self.lifetime = lifetime
        self.entries = OrderedDict()
        self.size = 0
        self.lock = Lock()

    def _discard(self, key):
        entry = self.entries.pop(key, None)
        if entry is not None:
            self.size -= len(entry[1])

    def discard(self, key):
        with self.lock:
            self._discard(key)

    def put(self, key, result):
        payload = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
        with self.lock:
            self._discard(key)
            if len(payload) > self.capacity:
                raise ValueError("Analysis exceeds the pending result budget.")
            while self.size + len(payload) > self.capacity:
                self._discard(next(iter(self.entries)))
            self.entries[key] = (monotonic() + self.lifetime, payload)
            self.size += len(payload)

    def get(self, key):
        with self.lock:
            now = monotonic()
            while self.entries and next(iter(self.entries.values()))[0] <= now:
                self._discard(next(iter(self.entries)))
            entry = self.entries.get(key)
        return json.loads(entry[1]) if entry else None


def record_inference(request, store, actor, result):
    owner, identifier = actor["id"], result["analysis_id"]
    pending = request.app.state.recent_analyses
    pending.put((owner, identifier), result)
    with store.connect(write=True) as db:
        db.execute("INSERT INTO workspace_inference(owner_id,id,source_sha256) VALUES(?,?,?)",
                   (owner, identifier, ""))
        store.log("analysis_completed", actor, resource=identifier,
                  details=str(result.get("patch_count") or 1), db=db)


def trusted_analysis(request, db, owner, identifier):
    marker = db.execute("SELECT source_sha256 FROM workspace_inference WHERE owner_id=? AND id=?",
                        (owner, identifier)).fetchone()
    if marker is None:
        return None
    if marker["source_sha256"] is None:
        raise HTTPException(404, "Analysis not found in your workspace.")
    saved = db.execute("SELECT summary,details,assets FROM workspace_analyses WHERE owner_id=? AND id=?",
                       (owner, identifier)).fetchone()
    if saved:
        return {**json.loads(saved["summary"]), **json.loads(saved["details"]), **json.loads(saved["assets"])}
    pending = request.app.state.recent_analyses.get((owner, identifier))
    if pending is None:
        raise HTTPException(410, "This unsaved analysis expired. Run Satellite Analysis again to export or save it.")
    return pending


def analysis_fields(result, location=None):
    """Separate the server result, personal map pin and display assets."""
    view = dict(result)
    patches = view.pop("patches", [])
    assets = {name: view.pop(name) for name in ("preview_data_url", "classification_grid_data_url") if name in view}
    geo = view.get("georeferencing") or {}
    center = None
    if geo.get("coordinates_available"):
        center = {"label": "GeoTIFF image center", "latitude": geo["center_latitude"], "longitude": geo["center_longitude"]}
        view["geographic_footprint"] = geo.get("footprint")
        view["geographic_bounds"] = geo.get("bounds")
    view["embedded_center"] = center
    if location:
        pin = location.model_dump()
        view["location"] = pin
        view["location_source"] = "geotiff" if center and pin == center else "manual"
    elif center:
        view["location"] = center
        view["location_source"] = "geotiff"
    if geo.get("scale_available"):
        view["ground_resolution_m"] = {"x": geo["gsd_x_m"], "y": geo["gsd_y_m"]}
    view["original_crs"] = geo.get("source_crs")
    view["map_patches"] = [
        {**patch, "probabilities": patch.get("probabilities", [])[:3]}
        for patch in patches if patch.get("geographic_footprint")
    ]
    view["id"] = view["analysis_id"]
    return view, {"patches": patches}, assets


def save_verified_explanation(request, owner, identifier, source_hash, rendered):
    with request.app.state.staff_store.connect(write=True) as db:
        state = db.execute("SELECT source_sha256 FROM workspace_inference WHERE owner_id=? AND id=?",
                           (owner, identifier)).fetchone()
        if state is None or state["source_sha256"] is None:
            return
        if state["source_sha256"] == "":
            if rendered is not None:
                request.app.state.recent_explanations.put((owner, identifier), rendered)
            else:
                request.app.state.recent_explanations.discard((owner, identifier))
        elif state["source_sha256"] == source_hash:
            row = db.execute("SELECT assets FROM workspace_analyses WHERE owner_id=? AND id=?", (owner, identifier)).fetchone()
            if row:
                assets = json.loads(row["assets"])
                if rendered is not None:
                    assets["verified_grad_cam"] = rendered
                else:
                    assets.pop("verified_grad_cam", None)
                db.execute("UPDATE workspace_analyses SET assets=? WHERE owner_id=? AND id=?",
                           (json.dumps(assets), owner, identifier))


def export_science(result, kind):
    if kind == "geojson":
        features = [
            {"type": "Feature", "geometry": patch["geographic_footprint"], "properties": {
                "row": patch["row"] + 1, "column": patch["column"] + 1, "land_cover": patch["predicted_class"],
                "confidence": patch.get("original_confidence", patch.get("confidence")),
                "checkpoint_sha256": result.get("checkpoint_sha256"), "model_release": result.get("model_release"),
                "date": result.get("timestamp"),
            }}
            for patch in (result.get("patches") or result.get("map_patches") or []) if patch.get("geographic_footprint")
        ]
        return {"type": "FeatureCollection", "features": features, "analysis_id": result.get("id"),
                "source_sha256": result.get("source_sha256"), "inference_provenance": result["inference_provenance"]}
    omitted = {"preview_data_url", "classification_grid_data_url", "thumbnail", "grad_cam", "verified_grad_cam", "reportAssets", "analysis_owner_id"}
    return {**{key: value for key, value in result.items() if key not in omitted}, "schema_version": 1,
            "displayed_confidence_mode": "original"}
