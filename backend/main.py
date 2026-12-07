import logging
import json
from asyncio import Semaphore, get_running_loop
import os
import sqlite3
import sys
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from time import perf_counter
from typing import Annotated, Literal

import torch
from anyio import CapacityLimiter, to_thread
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from uuid import uuid4

from .calibration import CALIBRATION_DIR, checkpoint_digest, load_calibrations
from .analysis_records import RecentAnalyses, record_inference, save_verified_explanation, trusted_analysis
from .analysis_report import router as report_router
from .config import (
    ENSEMBLE_SPECS, EUROSAT_PATCH_GROUND_M, FRONTEND, MAX_MULTIPATCH_TILES, MAX_UPLOAD_BYTES, MODELS, MODEL_SPECS, PHILIPPINE_MODEL_ID,
    EnsembleSpec, read_metrics, read_philippine_metrics,
)
from .inference import _data_url, _preview, classify, classify_automatic, classify_multi_patch, decode_image, decode_image_with_metadata, image_preview
from .gradcam import SUPPORTED_RESOLUTIONS, AttributionCache, cached_batch, gradcam, layer_for, patch_reference, prepare_explanation, report_explanation
from .model_loader import Classifier, load_models
from .offline_review_api import router as offline_review_router
from .runtime import InferenceGate, PreparedImages, RequestGuard, RuntimeMetrics, integer_setting, router as operations_router
from .reviewer_api import router as reviewer_router
from .sentinel import router as sentinel_router
from .staff_api import router as staff_router
from .staff_auth import StaffStore, optional_staff, private_cache_scope, staff_store
from .workspace import router as workspace_router
from .contributions import monitoring_router, router as contributions_router
from .studio_api import router as studio_router
from .research_studio import router as research_studio_router
from .studio_jobs import StudioWorker
from .studio_store import StudioError, StudioStore

logger = logging.getLogger(__name__)


def _model_input_size(classifier):
    if not isinstance(classifier, Classifier):
        return None
    return classifier.preprocess.transforms[0].size[0]


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.staff_store = StaffStore()
    if sys.platform == "win32" and os.getenv("TERRASCOPE_EE_PROJECT", "").strip():
        try:
            import truststore
        except ImportError:
            logger.warning("Install requirements-earth-engine.txt to use Windows certificate trust for Earth Engine.")
        else:
            # Configure the application before the Earth Engine client loads its HTTP transport.
            truststore.inject_into_ssl()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    if device.type == "cpu":
        torch.set_num_threads(min(4, os.cpu_count() or 1))
    app.state.runtime_metrics = RuntimeMetrics()
    app.state.inference_gate = InferenceGate()
    app.state.prepared_images = PreparedImages()
    app.state.recent_analyses = RecentAnalyses()
    app.state.recent_explanations = RecentAnalyses(capacity=24 * 1024 * 1024)
    app.state.recent_acquisitions = RecentAnalyses(capacity=4 * 1024 * 1024)
    app.state.explanation_slots = Semaphore(1)
    app.state.attribution_cache = AttributionCache()
    slots = integer_setting("TERRASCOPE_INTERACTIVE_SLOTS", 3, 1, 8)
    app.state.inference_capacity = CapacityLimiter(slots)
    app.state.inference_upload_slots = Semaphore(slots)
    app.state.inference_batch = integer_setting("TERRASCOPE_INFERENCE_BATCH", 16, 1, 32)
    app.state.suggestion_batch = integer_setting("TERRASCOPE_SUGGESTION_BATCH", 16, 1, 32)

    classifiers, errors = load_models(device)
    calibrations = load_calibrations(classifiers)
    metrics = read_metrics()
    checkpoint_hashes = {spec.id: checkpoint_digest(MODELS / spec.checkpoint)
                         for spec in MODEL_SPECS if spec.id in classifiers and (MODELS / spec.checkpoint).is_file()}
    for spec in ENSEMBLE_SPECS:
        if all(member_id in checkpoint_hashes for member_id, _ in spec.members):
            components = "|".join(f"{member_id}:{weight}:{checkpoint_hashes[member_id]}" for member_id, weight in spec.members)
            checkpoint_hashes[spec.id] = sha256(components.encode()).hexdigest()
    philippine_metrics = read_philippine_metrics(checkpoint_hashes)
    metrics_by_id = {row["id"]: row for row in [*metrics, *philippine_metrics]}
    specs = (*MODEL_SPECS, *ENSEMBLE_SPECS)
    specs_by_id = {spec.id: spec for spec in specs}
    ordered_specs = [specs_by_id[PHILIPPINE_MODEL_ID], *(specs_by_id[row["id"]] for row in metrics)]
    ordered_specs.extend(spec for spec in specs if spec not in ordered_specs)

    app.state.device = device
    app.state.classifiers = classifiers
    app.state.default_model = next((spec.id for spec in ordered_specs if spec.id in classifiers), None)
    app.state.metrics = metrics
    app.state.philippine_metrics = philippine_metrics
    app.state.models = [
        {
            **metrics_by_id.get(spec.id, {}),
            "id": spec.id,
            "name": spec.name,
            "architecture": spec.architecture,
            "available": spec.id in classifiers,
            "checkpoint_sha256": checkpoint_hashes.get(spec.id),
            "evaluation_verified": (spec.id in metrics_by_id) if spec.id == PHILIPPINE_MODEL_ID else None,
            "reason": errors.get(spec.id),
            "class_names": list(classifiers[spec.id].class_names) if spec.id in classifiers else [],
            "training_domain": (
                "Fine-tuned on reviewed Philippine Sentinel-2 RGB patches"
                if spec.id == PHILIPPINE_MODEL_ID else "EuroSAT RGB satellite patches (Europe)"
            ),
            "input_size_pixels": _model_input_size(classifiers.get(spec.id)),
            "calibration": calibrations.get(spec.id),
            **(
                {"components": [{"id": member_id, "weight": weight} for member_id, weight in spec.members]}
                if isinstance(spec, EnsembleSpec)
                else {"flip_tta": spec.flip_tta}
            ),
        }
        for spec in ordered_specs
    ]
    app.state.models_by_id = {model["id"]: model for model in app.state.models}
    worker = None
    app.state.studio_worker = None
    app.state.studio_store = None
    try:
        store = StudioStore()
        if PHILIPPINE_MODEL_ID in classifiers:
            app.state.studio_model_version = checkpoint_hashes.get(PHILIPPINE_MODEL_ID, "unknown")
        worker = StudioWorker(store, app.state)
        worker.start()
        app.state.studio_worker = worker if worker.thread.is_alive() else None
        app.state.studio_store = store
    except (OSError, sqlite3.Error, StudioError):
        logger.exception("Dataset Studio storage is unavailable")
    try:
        yield
    finally:
        if worker and worker.thread.is_alive():
            worker.stop()


app = FastAPI(title="TerraScope AI", lifespan=lifespan)
app.add_middleware(RequestGuard)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8000", "http://localhost:8000"],
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["*"],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[host.strip() for host in
                   os.getenv("TERRASCOPE_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",") if host.strip()])


@app.exception_handler(sqlite3.OperationalError)
async def database_operation_error(_request, error):
    if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
        return JSONResponse({"detail": "Storage is full. Free disk space before trying again."}, status_code=507)
    logger.error("A database operation failed", exc_info=error)
    return JSONResponse({"detail": "The database could not complete this operation."}, status_code=500)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "device": app.state.device.type,
        "default_model": app.state.default_model,
        "available_models": len(app.state.classifiers),
        "database_engine": "MySQL" if getattr(getattr(app.state, "staff_store", None), "mysql", None) else "SQLite",
    }


@app.get("/api/models")
def models():
    return {"default_model": app.state.default_model, "models": app.state.models}


@app.get("/api/metrics")
def metrics():
    return {"models": app.state.metrics, "philippines": app.state.philippine_metrics}


@app.get("/api/calibration/{model}/reliability.png")
def reliability_diagram(model: str):
    model_info = app.state.models_by_id.get(model)
    if model_info and (model_info["calibration"] or {}).get("available"):
        path = CALIBRATION_DIR / f"{model}-reliability.png"
        if path.is_file():
            return FileResponse(path, media_type="image/png")
    raise HTTPException(404, "A verified reliability diagram is unavailable for this model.")


def _resolve_model(model: str | None) -> dict:
    model_id = model or app.state.default_model
    if model_id is None:
        raise HTTPException(503, "No model checkpoint could be loaded. Check the server log and models folder.")
    model_info = app.state.models_by_id.get(model_id)
    if model_info is None:
        raise HTTPException(400, "Choose a supported model.")
    if not model_info["available"]:
        raise HTTPException(503, model_info["reason"])
    return model_info


async def _read_image_upload(file: UploadFile) -> bytes:
    contents = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(contents) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "Images must be 50 MB or smaller.")
    return contents


def _prediction_metadata(model_info: dict, filename: str | None) -> dict:
    return {
        "model": model_info["id"],
        "model_name": model_info["name"],
        "training_domain": model_info["training_domain"],
        "input_size_pixels": model_info["input_size_pixels"],
        "checkpoint_sha256": model_info.get("checkpoint_sha256"),
        "model_release": model_info.get("release_id"),
        "evaluation_split_sha256": model_info.get("split_sha256"),
        "filename": filename,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


def predict_contents(contents, model_info, operation, patch_width=None, *, staff_result=False):
    if operation == "single":
        image, georeferencing = decode_image(contents), None
    else:
        image, georeferencing = decode_image_with_metadata(contents)
    state = app.state
    classifier, device = state.classifiers[model_info["id"]], state.device
    with state.inference_gate.use(interactive=True):
        started = perf_counter()
        failed = True
        result = {}
        try:
            if operation == "single":
                result = {**classify(image, classifier, device), "width": image.width, "height": image.height}
            elif operation == "auto":
                result = classify_automatic(image, classifier, device, georeferencing, batch_size=state.inference_batch)
            else:
                result = classify_multi_patch(image, classifier, device, georeferencing, patch_width,
                                              batch_size=state.inference_batch)
            if staff_result:
                if "preview_data_url" not in result:
                    result["preview_data_url"] = _data_url(_preview(image), "JPEG")
                result["thumbnail"] = _data_url(_preview(image, 116), "JPEG", 78)
                result["source_sha256"] = sha256(contents).hexdigest()
            failed = False
            return result
        finally:
            state.runtime_metrics.record("interactive_inference", perf_counter() - started,
                                         0 if failed else len(result.get("patches", ())) or 1, failed)


async def run_prediction(file, model_info, operation, patch_width=None, *, prepared_contents=None, staff_result=False):
    try:
        async with app.state.inference_upload_slots:
            contents = prepared_contents if file is None else await _read_image_upload(file)
            return await to_thread.run_sync(partial(predict_contents, contents, model_info, operation, patch_width, staff_result=staff_result),
                                            limiter=app.state.inference_capacity)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except RuntimeError as error:
        logger.exception("Inference failed for %s", model_info["id"])
        raise HTTPException(500, "The model could not complete this analysis. Check the server log.") from error


async def completed_prediction(request, actor, result, model_info, filename):
    metadata = _prediction_metadata(model_info, filename)
    if actor:
        identifier = str(uuid4())
        acquired = request.app.state.recent_acquisitions.get((actor["id"], result["source_sha256"]))
        if acquired:
            metadata["imagery_provenance"] = acquired
        metadata.update(analysis_id=identifier, analysis_owner_id=actor["id"], inference_provenance="server_recorded")
        try:
            await run_in_threadpool(record_inference, request, staff_store(request), actor, {**result, **metadata})
        except sqlite3.Error:
            logger.exception("Could not record a server-owned analysis")
            raise HTTPException(503, "Analysis storage is unavailable. Try again when the workspace is available.") from None
    return {**result, **metadata}


@app.post("/api/predict")
async def predict(
    request: Request,
    file: Annotated[UploadFile, File()],
    model: Annotated[str | None, Form()] = None,
    actor=Depends(optional_staff),
):
    model_info = _resolve_model(model)
    result = await run_prediction(file, model_info, "single", staff_result=bool(actor))
    return await completed_prediction(request, actor, result, model_info, file.filename)


@app.post("/api/image-preview")
async def image_preview_endpoint(request: Request, file: Annotated[UploadFile, File()],
                                 reuse_upload: Annotated[bool, Form()] = False, actor=Depends(optional_staff)):
    contents = await _read_image_upload(file)
    try:
        preview = await run_in_threadpool(image_preview, contents)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if reuse_upload and not preview["patch_plan"].get("validation_error"):
        prepared = app.state.prepared_images
        token = prepared.put(contents, file.filename, private_cache_scope(request, actor))
        if token:
            get_running_loop().call_later(prepared.lifetime, prepared.discard, token)
            preview["prepared_image_token"] = token
    return preview


@app.post("/api/predict/auto")
async def predict_automatic(
    request: Request,
    file: Annotated[UploadFile | None, File()] = None,
    model: Annotated[str | None, Form()] = None,
    prepared_image_token: Annotated[str | None, Form(max_length=64)] = None,
    actor=Depends(optional_staff),
):
    model_info = _resolve_model(model)
    if file is not None:
        result = await run_prediction(file, model_info, "auto", staff_result=bool(actor))
        return await completed_prediction(request, actor, result, model_info, file.filename)
    if not prepared_image_token:
        raise HTTPException(422, "Upload an image or prepare its preview first.")
    prepared = app.state.prepared_images.get(prepared_image_token, private_cache_scope(request, actor))
    if prepared is None:
        raise HTTPException(410, "The prepared image expired. Upload the image again.")
    contents, filename = prepared
    result = await run_prediction(None, model_info, "auto", prepared_contents=contents, staff_result=bool(actor))
    return await completed_prediction(request, actor, result, model_info, filename)


@app.post("/api/predict/multi-patch")
async def predict_multi_patch(
    request: Request,
    file: Annotated[UploadFile, File()],
    model: Annotated[str | None, Form()] = None,
    patch_ground_width_m: Annotated[int, Form()] = EUROSAT_PATCH_GROUND_M,
    actor=Depends(optional_staff),
):
    model_info = _resolve_model(model)
    if patch_ground_width_m not in {320, 640, 1280, 2560}:
        raise HTTPException(400, "Patch footprint must be 320, 640, 1,280 or 2,560 metres.")

    result = await run_prediction(file, model_info, "multi", patch_ground_width_m, staff_result=bool(actor))

    return await completed_prediction(request, actor, result, model_info, file.filename)


def explain_patch(contents, row, column, target_class):
    state = app.state
    with state.inference_gate.use(interactive=True):
        return gradcam(contents, state.classifiers[PHILIPPINE_MODEL_ID], state.device, row, column, target_class)


@app.post("/api/predict/grad-cam")
async def explain_prediction(
    request: Request,
    model: Annotated[str, Form(max_length=80)],
    target_class: Annotated[str, Form(max_length=80)],
    checkpoint_sha256: Annotated[str, Form(min_length=64, max_length=64)],
    row: Annotated[int, Form(ge=0)],
    column: Annotated[int, Form(ge=0)],
    file: Annotated[UploadFile | None, File()] = None,
    prepared_image_token: Annotated[str | None, Form(max_length=64)] = None,
    actor=Depends(optional_staff),
):
    if model != PHILIPPINE_MODEL_ID:
        raise HTTPException(422, "Grad-CAM is available for Philippine ConvNeXt-Tiny.")
    info = _resolve_model(model)
    if checkpoint_sha256 != info.get("checkpoint_sha256"):
        raise HTTPException(409, "This result used a different checkpoint. Run Satellite Analysis again first.")
    try:
        async with app.state.inference_upload_slots:
            if file is None:
                prepared = app.state.prepared_images.get(prepared_image_token, private_cache_scope(request, actor)) if prepared_image_token else None
                if not prepared:
                    raise HTTPException(410, "The prepared image expired. Send the original image again.")
                contents = prepared[0]
            else:
                contents = await _read_image_upload(file)
            return await to_thread.run_sync(partial(explain_patch, contents, row, column, target_class),
                                            limiter=app.state.inference_capacity)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    except RuntimeError as error:
        logger.exception("Grad-CAM failed")
        raise HTTPException(500, "Grad-CAM could not complete. Check the server log.") from error


@app.post("/api/predict/grad-cam/stream")
async def stream_explanations(
    request: Request,
    model: Annotated[str, Form(max_length=80)],
    checkpoint_sha256: Annotated[str, Form(min_length=64, max_length=64)],
    targets: Annotated[str, Form(max_length=40_000)],
    mode: Annotated[Literal["single", "class", "entire"], Form()] = "single",
    method: Annotated[Literal["gradcam", "layercam"], Form()] = "gradcam",
    resolution: Annotated[int, Form()] = 7,
    file: Annotated[UploadFile | None, File()] = None,
    prepared_image_token: Annotated[str | None, Form(max_length=64)] = None,
    analysis_id: Annotated[str | None, Form(max_length=80)] = None,
    actor=Depends(optional_staff),
):
    if model != PHILIPPINE_MODEL_ID:
        raise HTTPException(422, "Grad-CAM is available for Philippine ConvNeXt-Tiny.")
    if resolution not in SUPPORTED_RESOLUTIONS:
        raise HTTPException(422, "Choose a supported native feature-map resolution.")
    info = _resolve_model(model)
    if checkpoint_sha256 != info.get("checkpoint_sha256"):
        raise HTTPException(409, "This result used a different checkpoint. Run Satellite Analysis again first.")
    try:
        selected = json.loads(targets)
        if not isinstance(selected, list) or not 1 <= len(selected) <= MAX_MULTIPATCH_TILES:
            raise ValueError
        if not all(isinstance(item, list) and len(item) == 3 and
                   type(item[0]) is int and type(item[1]) is int and isinstance(item[2], str) for item in selected):
            raise ValueError
        if len({(item[0], item[1]) for item in selected}) != len(selected):
            raise ValueError
        if (mode == "single" and len(selected) != 1) or (mode == "class" and len({item[2] for item in selected}) != 1):
            raise ValueError
    except ValueError as error:
        raise HTTPException(422, "Choose unique classified patches matching the selected explanation mode.") from error
    state = request.app.state
    scope = private_cache_scope(request, actor)
    if file is None:
        prepared = state.prepared_images.get(prepared_image_token, scope) if prepared_image_token else None
        if not prepared:
            raise HTTPException(410, "The prepared image expired. Send the original image again.")
        contents = prepared[0]
    else:
        contents = await _read_image_upload(file)
    classifier = state.classifiers[model]
    analysis = None
    source_hash = None
    if analysis_id:
        if not actor:
            raise HTTPException(404, "Analysis not found in your workspace.")
        def fetch_record():
            with staff_store(request).connect() as db:
                return trusted_analysis(request, db, actor["id"], analysis_id)
        analysis = await run_in_threadpool(fetch_record)
        if analysis is None:
            raise HTTPException(404, "Analysis not found in your workspace.")
        source_hash = await run_in_threadpool(lambda: sha256(contents).hexdigest())
        if source_hash != analysis["source_sha256"] or checkpoint_sha256 != analysis["checkpoint_sha256"]:
            raise HTTPException(409, "Use the original image and checkpoint for this recorded analysis.")
        recorded = {(patch["row"], patch["column"], patch["predicted_class"]) for patch in analysis.get("patches", [])}
        intended = set(map(tuple, selected))
        if mode == "class":
            recorded = {patch for patch in recorded if patch[2] == selected[0][2]}
        if not intended <= recorded or (mode != "single" and intended != recorded):
            raise HTTPException(422, "Choose the recorded prediction targets for this analysis.")

    def line(event, **data):
        return json.dumps({"event": event, **data}, separators=(",", ":")) + "\n"

    def compute(image, patches):
        with state.inference_gate.use(interactive=True):
            return cached_batch(state.attribution_cache, checkpoint_sha256, classifier, state.device,
                                image, patches, resolution, method, scope=scope)

    async def events():
        yield line("queued", total=len(selected))
        async with state.explanation_slots:
            try:
                if await request.is_disconnected():
                    return
                image, patches = await to_thread.run_sync(
                    partial(prepare_explanation, contents, selected, classifier.class_names, mode),
                    limiter=state.inference_capacity,
                )
                layer, _ = layer_for(classifier, resolution)
                reference = (await to_thread.run_sync(partial(patch_reference, image, patches[0]),
                                                      limiter=state.inference_capacity) if mode == "single" else None)
                yield line("started", total=len(patches), feature_layer=layer,
                           feature_map_size={"width": resolution, "height": resolution}, reference_data_url=reference)
                # Bound autograd memory independently of the prediction batch setting.
                batch_size = 4 if state.device.type == "cuda" else 2
                verified_tiles = []
                for index in range(0, len(patches), batch_size):
                    if await request.is_disconnected():
                        return
                    batch, cached = await to_thread.run_sync(
                        partial(compute, image, patches[index:index + batch_size]), limiter=state.inference_capacity)
                    if analysis is not None:
                        verified_tiles.extend(batch)
                    yield line("progress", completed=index + len(batch), total=len(patches), patches=batch, cached=cached)
                if analysis is not None and not await request.is_disconnected():
                    rendered = await run_in_threadpool(report_explanation, image, verified_tiles, analysis, mode, method, resolution)
                    await run_in_threadpool(save_verified_explanation, request, actor["id"], analysis_id, source_hash, rendered)
                yield line("done", total=len(patches))
            except ValueError as error:
                yield line("error", message=str(error))
            except RuntimeError:
                logger.exception("Grad-CAM stream failed")
                yield line("error", message="The model could not complete this explanation.")
            except sqlite3.Error:
                logger.exception("Could not retain the verified Grad-CAM report preview")
                yield line("done", total=len(patches), report_saved=False)

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "Content-Encoding": "identity", "X-Accel-Buffering": "no"})


app.include_router(sentinel_router)
app.include_router(report_router)
app.include_router(staff_router)
app.include_router(contributions_router)
app.include_router(monitoring_router)
app.include_router(workspace_router)
app.include_router(reviewer_router)
app.include_router(studio_router)
app.include_router(research_studio_router)
app.include_router(offline_review_router)
app.include_router(operations_router)
app.add_middleware(GZipMiddleware, minimum_size=4096)
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
