import logging
from dataclasses import dataclass

import timm
import torch
from torch import nn
from torchvision import models, transforms

from .config import ENSEMBLE_SPECS, MODEL_SPECS, MODELS, ModelSpec

logger = logging.getLogger(__name__)


class SmallCNN(nn.Module):
    def __init__(self, class_count: int):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv2d(3, 32, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
            nn.Conv2d(32, 64, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
            nn.Conv2d(64, 128, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
            nn.AdaptiveAvgPool2d(1),
        )
        self.classifier = nn.Linear(128, class_count)

    def forward(self, image):
        return self.classifier(self.features(image).flatten(1))


BUILDERS = {
    "resnet50": lambda class_count, _: models.resnet50(weights=None, num_classes=class_count),
    "resnet18": lambda class_count, _: models.resnet18(weights=None, num_classes=class_count),
    "vit_b_16": lambda class_count, image_size: models.vit_b_16(
        weights=None, num_classes=class_count, image_size=image_size
    ),
    "small_cnn": lambda class_count, _: SmallCNN(class_count),
}


class GroupedConvNeXt(nn.Module):
    def __init__(self, base: nn.Module, groups: tuple[tuple[int, ...], ...]):
        super().__init__()
        self.base = base
        self.groups = groups

    def forward(self, images):
        logits = self.base(images).float()
        return torch.stack([torch.logsumexp(logits[:, indices], dim=1) for indices in self.groups], dim=1)


@dataclass(frozen=True)
class Classifier:
    model: nn.Module
    preprocess: transforms.Compose
    class_names: tuple[str, ...]
    flip_tta: bool
    rotate_tta: bool = False

    def probabilities(self, image, device):
        return self.probabilities_batch([image], device)[0]

    def logits_batch(self, images, device):
        if self.flip_tta or self.rotate_tta:
            raise ValueError("The deployed predictor averages probabilities from multiple views.")
        tensor = torch.stack([self.preprocess(image) for image in images]).to(device)
        return self.model(tensor)

    def probabilities_batch(self, images, device):
        if not self.flip_tta and not self.rotate_tta:
            return self.logits_batch(images, device).softmax(dim=1)
        tensor = torch.stack([self.preprocess(image) for image in images]).to(device)
        batch_size = tensor.shape[0]
        if self.flip_tta:
            views = (tensor, tensor.flip((-1,)), tensor.flip((-2,)))
        else:
            views = (tensor, *(tensor.rot90(k, (-2, -1)) for k in (1, 2, 3)), tensor.flip((-1,)))
        scores = self.model(torch.cat(views)).softmax(dim=1)
        return scores.reshape(len(views), batch_size, -1).mean(dim=0)


@dataclass(frozen=True)
class Ensemble:
    members: tuple[tuple[Classifier, float], ...]
    class_names: tuple[str, ...]

    def probabilities(self, image, device):
        return torch.stack([
            classifier.probabilities(image, device) * weight
            for classifier, weight in self.members
        ]).sum(dim=0)

    def probabilities_batch(self, images, device):
        return torch.stack([
            classifier.probabilities_batch(images, device) * weight
            for classifier, weight in self.members
        ]).sum(dim=0)


def load_classifier(spec: ModelSpec, device: torch.device) -> Classifier:
    checkpoint = torch.load(MODELS / spec.checkpoint, map_location="cpu", weights_only=True, mmap=True)
    class_names = tuple(checkpoint["class_names"])
    output_count = len(class_names)
    groups = ()
    if spec.grouped_checkpoint:
        if (checkpoint["mode"] != "grouped" or checkpoint["model_name"] != spec.timm_name
                or checkpoint.get("smoke_test") is not False):
            raise ValueError(f"Expected a full grouped {spec.timm_name} checkpoint")
        original_classes = tuple(checkpoint["original_classes"])
        remap = checkpoint["remap"]
        if (len(class_names) != 8 or len(set(class_names)) != 8 or len(set(original_classes)) != 10
                or len(original_classes) != 10 or set(remap) != set(original_classes)
                or set(remap.values()) != set(class_names)):
            raise ValueError("Invalid Philippine checkpoint class mapping")
        output_count = len(original_classes)
        groups = tuple(
            tuple(i for i, original in enumerate(original_classes) if remap[original] == name)
            for name in class_names
        )
    elif spec.timm_name:
        if checkpoint["model_type"] != "timm" or checkpoint["model_name"] != spec.timm_name:
            raise ValueError(f"Expected timm checkpoint {spec.timm_name}")
    elif checkpoint["model_type"] != spec.architecture:
        raise ValueError(f"Expected checkpoint {spec.architecture}, found {checkpoint['model_type']}")

    image_size = int(checkpoint["image_size"])
    interpolation = transforms.InterpolationMode(checkpoint.get("interpolation", "bilinear"))
    preprocessing = transforms.Compose([
        transforms.Resize((image_size, image_size), interpolation=interpolation),
        transforms.ToTensor(),
        transforms.Normalize(checkpoint["mean"], checkpoint["std"]),
    ])

    # Shape the module without allocating random weights before assigning the trained tensors.
    with torch.device("meta"):
        if spec.timm_name:
            model = timm.create_model(spec.timm_name, pretrained=False, num_classes=output_count)
        else:
            model = BUILDERS[spec.architecture](output_count, image_size)
        if groups:
            model = GroupedConvNeXt(model, groups)
    model.load_state_dict(checkpoint["model_state_dict"], strict=True, assign=True)
    model.to(device).eval().requires_grad_(False)
    return Classifier(model, preprocessing, class_names, spec.flip_tta, bool(groups and checkpoint["tta"]))


def load_models(device: torch.device):
    classifiers = {}
    errors = {}
    for spec in MODEL_SPECS:
        try:
            classifiers[spec.id] = load_classifier(spec, device)
        except FileNotFoundError:
            errors[spec.id] = f"Missing checkpoint: {spec.checkpoint}"
        except Exception:
            logger.exception("Unable to load %s", spec.checkpoint)
            errors[spec.id] = f"Could not load {spec.checkpoint}. Check the server log."
    model_names = {spec.id: spec.name for spec in MODEL_SPECS}
    for spec in ENSEMBLE_SPECS:
        unavailable = [model_names[member_id] for member_id, _ in spec.members if member_id not in classifiers]
        if unavailable:
            errors[spec.id] = f"Requires available checkpoints for {', '.join(unavailable)}."
            continue
        members = tuple((classifiers[member_id], weight) for member_id, weight in spec.members)
        class_names = members[0][0].class_names
        if any(classifier.class_names != class_names for classifier, _ in members):
            errors[spec.id] = "Checkpoint class orders do not match."
            continue
        classifiers[spec.id] = Ensemble(members, class_names)
    return classifiers, errors
