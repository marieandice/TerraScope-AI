"""Patch-local attribution from the frozen Philippine ConvNeXt-Tiny checkpoint."""

from base64 import b64decode, b64encode
from collections import OrderedDict
from hashlib import sha256

import numpy as np
import torch
from PIL import Image, ImageDraw
from torch import nn

from .inference import NODATA_COLOR, _build_patch_plan, _data_url, _preview, decode_image_with_metadata
from .model_loader import GroupedConvNeXt

SUPPORTED_RESOLUTIONS = (7, 14, 28, 56)
PALETTE = np.array([(21, 19, 75), (54, 40, 129), (152, 42, 112), (235, 89, 60), (255, 224, 115)])


class AttributionCache:
    """Bounded native maps. Call under the model's inference gate."""

    def __init__(self, limit=3072):
        self.limit = limit
        self.maps = OrderedDict()

    def get(self, key):
        self.maps.move_to_end(key)
        return self.maps[key]

    def put(self, key, value):
        self.maps[key] = value
        self.maps.move_to_end(key)
        if len(self.maps) > self.limit:
            self.maps.popitem(last=False)


def layer_for(classifier, resolution):
    model = classifier.model
    if not isinstance(model, GroupedConvNeXt) or resolution not in SUPPORTED_RESOLUTIONS:
        raise ValueError("This Grad-CAM feature layer is unavailable for the selected model.")
    stage = 3 - SUPPORTED_RESOLUTIONS.index(resolution)
    number = len(model.base.stages[stage].blocks) - 1
    name = f"base.stages.{stage}.blocks.{number}.conv_dw"
    layer = model.get_submodule(name)
    if not isinstance(layer, nn.Conv2d):
        raise ValueError("The selected feature layer is not convolutional.")
    return name, layer


def explain_native(classifier, device, crops, targets, resolution=7, method="gradcam"):
    """Return one positive, independently normalized spatial map per crop."""
    name, layer = layer_for(classifier, resolution)
    if method not in ("gradcam", "layercam"):
        raise ValueError("Choose Grad-CAM or Layer-CAM.")
    views = [(0, None)]
    if classifier.flip_tta:
        views += [(0, -1), (0, -2)]
    elif classifier.rotate_tta:
        views += [(1, None), (2, None), (3, None), (0, -1)]
    activations = None

    def capture(_module, _inputs, output):
        nonlocal activations
        activations = output

    aligned = []
    with torch.enable_grad():
        tensor = torch.stack([classifier.preprocess(crop) for crop in crops]).to(device)
        indexes = torch.tensor([classifier.class_names.index(target) for target in targets], device=device)
        hook = layer.register_forward_hook(capture)
        try:
            for rotation, flip in views:
                view = tensor.rot90(rotation, (-2, -1)) if rotation else tensor
                if flip is not None:
                    view = view.flip((flip,))
                logits = classifier.model(view.detach().requires_grad_(True)).float()
                scores = logits.softmax(1) if len(views) > 1 else logits
                gradient, = torch.autograd.grad(scores.gather(1, indexes[:, None]).sum(), activations)
                # Layer-CAM preserves per-location positive gradients instead of pooling them.
                weights = gradient.clamp_min(0) if method == "layercam" else gradient.mean(dim=(-2, -1), keepdim=True)
                support = (weights * activations.detach()).sum(dim=1)
                if flip is not None:
                    support = support.flip((flip,))
                if rotation:
                    support = support.rot90(-rotation, (-2, -1))
                aligned.append(support)
        finally:
            hook.remove()
    native = torch.stack(aligned).mean(0).relu().cpu().numpy()
    if native.shape[1:] != (resolution, resolution):
        raise ValueError(f"The selected feature layer has native dimensions {native.shape[2]} × {native.shape[1]}.")
    maps = []
    for response in native:
        maximum = response.max()
        if not np.isfinite(response).all() or maximum <= 0:
            maps.append(None)
        else:
            maps.append(np.rint(response / maximum * 255).astype(np.uint8).tobytes())
    return name, len(views), maps


def prepare_explanation(contents, targets, class_names, mode="single"):
    image, metadata = decode_image_with_metadata(contents)
    plan, valid = _build_patch_plan(image, metadata)
    if plan["validation_error"]:
        raise ValueError(plan["validation_error"])
    positions = {(p["row"], p["column"]): p for p in valid}
    selected = []
    for row, column, label in targets:
        if (row, column) not in positions:
            raise ValueError("Choose a complete classified patch. Excluded patches have no Grad-CAM explanation.")
        if label not in class_names:
            raise ValueError("The predicted class is unavailable in this checkpoint.")
        selected.append({**positions[row, column], "predicted_class": label})
    if mode == "entire" and len(selected) != len(valid):
        raise ValueError("Entire Image requires the predicted classes for every valid classified patch.")
    return image, selected


def patch_crop(image, patch):
    x, y, width, height = (patch[key] for key in ("x", "y", "width", "height"))
    return image.crop((x, y, x + width, y + height)).convert("RGB")


def cached_batch(cache, checkpoint, classifier, device, image, patches, resolution, method, *, scope=None):
    keys, pending = [], {}
    for patch in patches:
        crop = patch_crop(image, patch)
        label = patch["predicted_class"]
        digest = sha256(crop.tobytes()).digest()
        key = (scope, checkpoint, crop.size, digest, label, resolution, method)
        keys.append(key)
        if key not in cache.maps:
            pending[key] = (crop, label)
    results = {key: cache.get(key) for key in keys if key in cache.maps}
    if pending:
        crops, labels = zip(*pending.values())
        _, _, maps = explain_native(classifier, device, crops, labels, resolution, method)
        for key, value in zip(pending, maps):
            cache.put(key, value)
            results[key] = value
    return [
        {**patch, "intensity": b64encode(results[key]).decode("ascii") if results[key] is not None else None}
        for patch, key in zip(patches, keys)
    ], len(keys) - len(pending)


def gradcam(contents, classifier, device, row, column, target_class):
    """Keep the original single-patch API response available."""
    image, patches = prepare_explanation(contents, [(row, column, target_class)], classifier.class_names)
    crop = patch_crop(image, patches[0])
    layer, views, [data] = explain_native(classifier, device, [crop], [target_class])
    if data is None:
        raise ValueError("Grad-CAM found no positive spatial evidence for this class in the selected patch.")
    native = Image.frombytes("L", (7, 7), data).resize((256, 256), Image.Resampling.BILINEAR)
    intensity = np.asarray(native)
    colors = np.stack([np.interp(intensity, np.linspace(0, 255, len(PALETTE)), PALETTE[:, c])
                       for c in range(3)], axis=-1).astype("uint8")
    return {
        "row": row, "column": column, "predicted_class": target_class, "feature_layer": layer,
        "feature_map_size": {"width": 7, "height": 7}, "views": views,
        "original_data_url": _data_url(crop.resize((256, 256), Image.Resampling.BICUBIC), "PNG"),
        "heatmap_data_url": _data_url(Image.fromarray(colors), "PNG"),
    }


def patch_reference(image, patch):
    return _data_url(_preview(patch_crop(image, patch), 768), "JPEG")


def report_explanation(image, tiles, analysis, mode, method, resolution):
    """Render a bounded report preview from the server's native attribution maps."""
    if not any(tile["intensity"] is not None for tile in tiles):
        return None
    first = tiles[0]
    single = mode == "single"
    reference = patch_crop(image, first) if single else image.convert("RGB")
    original = _preview(reference, 512)
    overlay = original.copy()
    heatmap = Image.new("RGB", original.size, "#101a18")
    draw = ImageDraw.Draw(heatmap)
    x0, y0 = (first["x"], first["y"]) if single else (0, 0)
    sx, sy = original.width / reference.width, original.height / reference.height

    def rectangle(patch):
        left, top = patch["x"] - x0, patch["y"] - y0
        return (round(left * sx), round(top * sy), round((left + patch["width"]) * sx),
                round((top + patch["height"]) * sy))

    if not single:
        overlay_draw = ImageDraw.Draw(overlay)
        for patch in analysis.get("excluded_patches", []):
            left, top, right, bottom = rectangle(patch)
            if right > left and bottom > top:
                bounds = left, top, right - 1, bottom - 1
                draw.rectangle(bounds, fill=NODATA_COLOR)
                overlay_draw.rectangle(bounds, fill=NODATA_COLOR)
    for tile in tiles:
        if tile["intensity"] is None:
            continue
        left, top, right, bottom = rectangle(tile)
        if right <= left or bottom <= top:
            continue
        resolution_shape = (resolution, resolution)
        native = Image.frombytes("L", resolution_shape, b64decode(tile["intensity"]))
        intensity = np.asarray(native.resize((right - left, bottom - top), Image.Resampling.BILINEAR))
        colors = np.stack([np.interp(intensity, np.linspace(0, 255, len(PALETTE)), PALETTE[:, channel])
                           for channel in range(3)], axis=-1).astype("uint8")
        raster = Image.fromarray(colors)
        heatmap.paste(raster, (left, top))
        overlay.paste(Image.blend(original.crop((left, top, right, bottom)), raster, .52), (left, top))
    scores = {(p["row"], p["column"]): p.get("original_confidence") for p in analysis.get("patches", [])}
    return {"row":first["row"], "column":first["column"], "mode":mode, "method":method, "resolution":resolution,
            "predicted_class":None if mode == "entire" else first["predicted_class"],
            "original_confidence":scores.get((first["row"], first["column"])) if single else None,
            "original_data_url":_data_url(original, "JPEG"), "heatmap_data_url":_data_url(heatmap,"PNG"),
            "overlay_data_url":_data_url(overlay,"PNG")}
