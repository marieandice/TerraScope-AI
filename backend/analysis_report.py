"""Generate an A4 report from recorded inference or a labelled browser snapshot."""

from base64 import b64decode
from binascii import Error as Base64Error
from io import BytesIO
import logging
import sqlite3
from xml.sax.saxutils import escape
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from PIL import Image as PillowImage, ImageColor, ImageDraw
from pydantic import BaseModel, Field, FiniteFloat
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .analysis_records import AnalysisLocation, analysis_fields, trusted_analysis
from .config import FRONTEND, MAX_MULTIPATCH_TILES
from .inference import CLASS_COLORS, NODATA_COLOR
from .staff_auth import optional_staff, staff_store

router = APIRouter(prefix="/api", tags=["Analysis reports"])
logger = logging.getLogger(__name__)
GREEN = colors.HexColor("#0d583f")
INK = colors.HexColor("#18342b")
MUTED = colors.HexColor("#486259")
LINE = colors.HexColor("#cbded5")
LIGHT = colors.HexColor("#eef6f2")
STYLES = {
    "title": ParagraphStyle("Report title", fontName="Helvetica-Bold", fontSize=25, leading=31, textColor=GREEN),
    "section": ParagraphStyle("Section", fontName="Helvetica-Bold", fontSize=13, leading=17, textColor=GREEN,
                              spaceBefore=12, spaceAfter=6, keepWithNext=True),
    "body": ParagraphStyle("Body", fontSize=9, leading=13, textColor=INK, splitLongWords=True),
    "note": ParagraphStyle("Note", fontSize=8.5, leading=12, textColor=MUTED, spaceBefore=5),
    "column": ParagraphStyle("Column", fontName="Helvetica-Bold", fontSize=8.5, leading=11, textColor=GREEN),
    "number": ParagraphStyle("Number", fontSize=9, leading=13, textColor=INK, alignment=TA_RIGHT),
}


class PatchScore(BaseModel):
    row: int = Field(ge=0, le=MAX_MULTIPATCH_TILES)
    column: int = Field(ge=0, le=MAX_MULTIPATCH_TILES)
    predicted_class: str = Field(max_length=80)
    original_confidence: FiniteFloat | None = Field(default=None, ge=0, le=1)


class DistributionRow(BaseModel):
    class_name: str = Field(max_length=80)
    patch_count: int | None = Field(default=None, ge=0)
    coverage_share: FiniteFloat | None = Field(default=None, ge=0, le=1)
    mean_confidence: FiniteFloat | None = Field(default=None, ge=0, le=1)
    estimated_area_m2: FiniteFloat | None = Field(default=None, gt=0)


class GradCamReport(BaseModel):
    row: int = Field(default=0, ge=0, le=MAX_MULTIPATCH_TILES)
    column: int = Field(default=0, ge=0, le=MAX_MULTIPATCH_TILES)
    predicted_class: str | None = Field(default=None, max_length=80)
    original_confidence: FiniteFloat | None = Field(default=None, ge=0, le=1)
    mode: Literal["single", "class", "entire"] = "single"
    method: Literal["gradcam", "layercam"] = "gradcam"
    resolution: int | None = Field(default=None, ge=1, le=56)
    original_data_url: str = Field(max_length=1_600_000)
    heatmap_data_url: str = Field(max_length=1_600_000)
    overlay_data_url: str | None = Field(default=None, max_length=1_600_000)


class ExcludedBounds(BaseModel):
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)


class AnalysisReport(BaseModel):
    id: str = Field(max_length=128)
    date: str | None = Field(default=None, max_length=80)
    filename: str | None = Field(default=None, max_length=350)
    model: str | None = Field(default=None, max_length=140)
    source: str | None = Field(default=None, max_length=300)
    acquired: str | None = Field(default=None, max_length=80)
    location: str | None = Field(default=None, max_length=300)
    latitude: FiniteFloat | None = Field(default=None, ge=-90, le=90)
    longitude: FiniteFloat | None = Field(default=None, ge=-180, le=180)
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)
    patch_width: int | None = Field(default=None, gt=0)
    patch_height: int | None = Field(default=None, gt=0)
    resolution_x: FiniteFloat | None = Field(default=None, gt=0)
    resolution_y: FiniteFloat | None = Field(default=None, gt=0)
    total: int | None = Field(default=None, ge=0)
    classified: int | None = Field(default=None, ge=0)
    excluded: int | None = Field(default=None, ge=0)
    coverage: FiniteFloat | None = Field(default=None, ge=0, le=1)
    mean_confidence: FiniteFloat | None = Field(default=None, ge=0, le=1)
    multi_patch: bool = False
    preview: str | None = Field(default=None, max_length=4_500_000)
    thumbnail_only: bool = False
    grid: str | None = Field(default=None, max_length=4_500_000)
    excluded_bounds: list[ExcludedBounds] = Field(default_factory=list, max_length=MAX_MULTIPATCH_TILES)
    distribution: list[DistributionRow] = Field(default_factory=list, max_length=40)
    patch_scores: list[PatchScore] = Field(default_factory=list, max_length=MAX_MULTIPATCH_TILES)
    grad_cam: GradCamReport | None = None
    checkpoint_sha256: str | None = Field(default=None, max_length=64)
    source_sha256: str | None = Field(default=None, max_length=64)
    provenance: Literal["server_recorded", "legacy_browser_record", "browser_report"] = "browser_report"
    verified_explanation: bool = False


def trusted_report(result, presentation, pending_explanation=None):
    if "id" not in result:
        location = None
        if presentation.latitude is not None and presentation.longitude is not None:
            location = AnalysisLocation(latitude=presentation.latitude, longitude=presentation.longitude,
                                        label=presentation.location or "")
        summary, details, assets = analysis_fields(result, location)
        result = {**summary, **details, **assets}
    geo = result.get("georeferencing") or {}
    location = result.get("embedded_center") or result.get("location") or {}
    source = result.get("imagery_provenance") or {}
    plan = result.get("patch_plan") or result
    size = plan.get("patch_size_pixels") or {}
    multi = result.get("analysis_mode") == "multi_patch"
    patches = result.get("patches", [])
    scores = [{**patch, "original_confidence": patch.get("original_confidence", patch.get("confidence"))} for patch in patches]
    distribution = result.get("class_distribution", []) if multi else [{
        "class_name": result["predicted_class"], "patch_count": 1, "coverage_share": 1,
        "mean_confidence": result.get("original_confidence", result.get("confidence")),
        "estimated_area_m2": patches[0].get("estimated_area_m2") if patches else None,
    }]
    if not (geo.get("affine") and geo.get("source_crs") and result.get("geographic_footprint")):
        distribution = [{**row, "estimated_area_m2": None} for row in distribution]
    verified_cam = result.get("verified_grad_cam") or pending_explanation
    return AnalysisReport(
        id=result["id"], date=result["timestamp"], filename=(result.get("filename") or "")[:350],
        model=result.get("model_name"), source=f"Sentinel-2 · {source['collection']}" if source.get("collection") else "Submitted satellite image",
        acquired=source.get("scene_date_min"),
        location=location.get("label") if result.get("embedded_center") else (f"User-selected · {location.get('label') or 'Map pin'}"[:300] if location else None),
        latitude=location.get("latitude"), longitude=location.get("longitude"),
        width=plan.get("width"), height=plan.get("height"), patch_width=size.get("width"), patch_height=size.get("height"),
        resolution_x=geo.get("gsd_x_m"), resolution_y=geo.get("gsd_y_m"),
        total=plan.get("candidate_patch_count", 1), classified=plan.get("patch_count", 1),
        excluded=plan.get("omitted_nodata_patches", 0), coverage=plan.get("coverage_fraction", 1),
        mean_confidence=(result.get("confidence_summary") or {}).get("mean"), multi_patch=multi,
        preview=result.get("preview_data_url"), grid=result.get("classification_grid_data_url"),
        excluded_bounds=plan.get("excluded_patches", []), distribution=distribution, patch_scores=scores,
        grad_cam=verified_cam or presentation.grad_cam, verified_explanation=bool(verified_cam),
        provenance="server_recorded", checkpoint_sha256=result.get("checkpoint_sha256"),
        source_sha256=result.get("source_sha256"),
    )


def para(value, style="body"):
    return Paragraph(escape(str(value if value not in (None, "") else "Unavailable")), STYLES[style])


def pct(value):
    return f"{value:.1%}" if value is not None else "Unavailable"


def decode_preview(url):
    if not url:
        return None
    try:
        header, data = url.split(",", 1)
        if header not in ("data:image/jpeg;base64", "data:image/png;base64", "data:image/webp;base64"):
            raise ValueError("Unexpected image format")
        with PillowImage.open(BytesIO(b64decode(data, validate=True)), formats=("JPEG", "PNG", "WEBP")) as image:
            if max(image.size) > 1600:
                raise ValueError("Preview is too large")
            return image.convert("RGB")
    except (OSError, SyntaxError, ValueError, Base64Error, PillowImage.DecompressionBombError) as error:
        raise HTTPException(422, "A saved report image is unreadable.") from error


def thumbnail(image, max_width, max_height):
    scale = min(max_width / image.width, max_height / image.height)
    storage = BytesIO()
    image.save(storage, "PNG")
    storage.seek(0)
    flowable = Image(storage, width=image.width * scale, height=image.height * scale)
    flowable.hAlign = "CENTER"
    return flowable


def image_panel(images, width):
    cell = width / len(images)
    captions, artwork = [], []
    for caption, image in images:
        captions.append(para(caption, "column"))
        artwork.append(thumbnail(image, cell - 16, 167) if image else para("Image unavailable in this saved record.", "note"))
    table = Table([captions, artwork], colWidths=[cell] * len(images))
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("BOX", (0, 0), (-1, -1), 0.5, LINE),
        ("INNERGRID", (0, 0), (-1, -1), 0.5, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (0, 1), (-1, -1), "CENTER"),
        ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return table


def data_table(headers, rows, widths):
    table = Table([[para(label, "column") for label in headers], *rows], colWidths=widths, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), LIGHT), ("LINEBELOW", (0, 0), (-1, 0), 0.7, LINE),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7faf8")]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return table


def metadata_table(report, width):
    def dimensions(x, y, unit):
        return f"{x:g} × {y:g} {unit}" if x is not None and y is not None else None

    coordinate = (f"{report.latitude:.6f}, {report.longitude:.6f} (WGS84)"
                  if report.latitude is not None and report.longitude is not None else None)
    fields = [
        ("Analysis ID", report.id, "Analysis date", report.date),
        ("Image", report.filename, "AI model", report.model),
        ("Imagery source", report.source, "Acquired", report.acquired),
        ("Location", report.location, "Coordinates", coordinate),
        ("Image dimensions", dimensions(report.width, report.height, "px"),
         "Patch size", dimensions(report.patch_width, report.patch_height, "px")),
        ("Spatial resolution", dimensions(report.resolution_x, report.resolution_y, "m/px"),
         "Analysis type", "Multi-patch" if report.multi_patch else "Single patch"),
    ]
    rows = [[para(label, "column"), para(value), para(other, "column"), para(other_value)]
            for label, value, other, other_value in fields]
    table = Table(rows, colWidths=[width * fraction for fraction in (.17, .33, .17, .33)])
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("ROWBACKGROUNDS", (0, 0), (-1, -1), [LIGHT, colors.white])]))
    return table


def classification_grid(report):
    grid = decode_preview(report.grid)
    if grid and report.width and report.height and report.excluded_bounds:
        draw = ImageDraw.Draw(grid)
        sx, sy = grid.width / report.width, grid.height / report.height
        for patch in report.excluded_bounds:
            if patch.x + patch.width > report.width or patch.y + patch.height > report.height:
                continue
            left, top = round(patch.x * sx), round(patch.y * sy)
            right = round((patch.x + patch.width) * sx) - 1
            bottom = round((patch.y + patch.height) * sy) - 1
            if right >= left and bottom >= top:
                draw.rectangle((left, top, right, bottom), fill=NODATA_COLOR)
    return grid


def report_pdf(report):
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=A4, leftMargin=38, rightMargin=38, topMargin=57, bottomMargin=47,
                                 title="TerraScope AI | Satellite Analysis Report", author="TerraScope AI")
    width = document.width - 12
    logo = ImageReader(str(FRONTEND / "assets" / "terrascope-logo.png"))

    def brand(canvas, doc):
        _, height = A4
        canvas.drawImage(logo, 44, height - 44, 24, 24, mask="auto")
        canvas.setFont("Helvetica-Bold", 10)
        canvas.setFillColor(GREEN)
        canvas.drawString(75, height - 35, "TerraScope AI  /  Earth Observation")
        canvas.setStrokeColor(LINE)
        canvas.line(44, 40, A4[0] - 44, 40)
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(MUTED)
        canvas.drawString(44, 26, "Satellite land-cover analysis")
        canvas.drawRightString(A4[0] - 44, 26, f"Page {doc.page}")

    provenance = {
        "server_recorded": "Classification and imagery preview from server-recorded inference.",
        "legacy_browser_record": "Legacy analysis. This report uses the browser snapshot saved before server provenance was available.",
        "browser_report": "Guest analysis. This report uses a browser snapshot.",
    }[report.provenance]
    story = [para("Satellite Analysis Report", "title"), Spacer(1, 7), metadata_table(report, width), para(provenance, "note")]
    if report.source_sha256:
        story.append(para(f"Source image SHA-256 {report.source_sha256}", "note"))
    if report.checkpoint_sha256:
        story.append(para(f"Checkpoint SHA-256 {report.checkpoint_sha256}", "note"))
    story.append(para("Analysis imagery", "section"))
    caption = "Saved thumbnail of original image" if report.thumbnail_only else "Original satellite image"
    panels = [(caption, decode_preview(report.preview))]
    if report.multi_patch:
        panels.append(("Classification grid", classification_grid(report)))
    elif report.distribution:
        original = panels[0][1]
        name = report.distribution[0].class_name
        overlay = None
        if original:
            color = ImageColor.getrgb(CLASS_COLORS.get(name, "#408469"))
            overlay = PillowImage.blend(original, PillowImage.new("RGB", original.size, color), .30)
            ImageDraw.Draw(overlay).rectangle((0, 0, overlay.width - 1, overlay.height - 1),
                                             outline=color, width=max(1, min(overlay.size) // 35))
        panels.append((f"Single-patch classification • {name}", overlay))
    story.append(image_panel(panels, width))
    if report.excluded:
        story.append(para("Slate gray grid cells indicate NoData / Excluded patches.", "note"))
    story.extend([para("Patch coverage", "section"), data_table(
        ["Total full patches", "Classified patches", "Excluded NoData", "Valid image coverage"],
        [[para(report.total), para(report.classified), para(report.excluded), para(pct(report.coverage))]],
        [width / 4] * 4)])
    if report.mean_confidence is not None:
        story.append(para(f"Mean original confidence across classified patches: {pct(report.mean_confidence)}", "note"))
    story.append(para("Land-cover distribution", "section"))
    if report.distribution:
        rows = []
        for category in report.distribution:
            share = category.coverage_share
            bar = Drawing(width * .27, 14)
            if share is not None:
                bar.add(Rect(0, 4, width * .17, 6, fillColor=LIGHT, strokeColor=None))
                bar.add(Rect(0, 4, width * .17 * share, 6,
                             fillColor=colors.HexColor(CLASS_COLORS.get(category.class_name, "#408469")), strokeColor=None))
                bar.add(String(width * .18, 3, pct(share), fontSize=8, fillColor=INK))
            area = (f"{category.estimated_area_m2 / 1_000_000:,.3f} km²"
                    if category.estimated_area_m2 is not None else "—")
            rows.append([para(category.class_name), para(category.patch_count, "number"), bar if share is not None else para("—"),
                         para(pct(category.mean_confidence), "number"), para(area, "number")])
        story.append(data_table(["Predicted class", "Patches", "Share of valid coverage", "Original confidence¹", "Est. area"],
                                rows, [width * part for part in (.22, .11, .29, .21, .17)]))
        story.append(para("¹ Mean predicted-class confidence when multiple patches share the class.", "note"))
    else:
        story.append(para("Class distribution was unavailable in this saved record."))
    story.extend([para("Interpretation and limitations", "section"),
                  para("Confidence is a model score for the predicted class. Measured accuracy requires comparison with known labels. "
                       "Each classified patch receives one class, even when several land-cover types are present. Estimated areas use "
                       "whole patch footprints. Coverage excludes unusable patches and incomplete image edges. Results can be less "
                       "reliable in unfamiliar geographies or under different imagery conditions.")])
    if report.grad_cam:
        cam = report.grad_cam
        original, heatmap = decode_preview(cam.original_data_url), decode_preview(cam.heatmap_data_url)
        overlay = decode_preview(cam.overlay_data_url) if cam.overlay_data_url else PillowImage.blend(original, heatmap.resize(original.size), .52)
        method = "Layer-CAM" if cam.method == "layercam" else "Grad-CAM"
        if cam.mode == "single":
            detail = f"Patch R{cam.row + 1}C{cam.column + 1} · {cam.predicted_class} · {pct(cam.original_confidence)} original confidence"
        else:
            detail = f"Selected class · {cam.predicted_class}" if cam.mode == "class" else "Entire image · predicted class for each patch"
        if cam.resolution:
            detail += f" · {cam.resolution} × {cam.resolution} native features"
        story.extend([PageBreak(), para(f"{method} explanation", "section"), para(detail),
                      Spacer(1, 9), image_panel([("Original imagery", original), (f"{method} heatmap", heatmap), ("Heatmap overlay", overlay)], width),
                      para("Yellow indicates stronger positive contribution within a patch. Stitched patch maps are normalized separately. "
                           "Their values cannot be compared across patches or used as land-cover boundaries. " +
                           ("Rendered from the server's attribution maps for the recorded image and class targets."
                            if report.verified_explanation else "This supplemental illustration comes from the browser workspace."), "note")])
    if report.multi_patch and report.patch_scores:
        if not report.grad_cam:
            story.append(PageBreak())
        story.extend([para("Classified patch scores", "section"),
                      data_table(["Patch", "Predicted class", "Original confidence"],
                                 [[para(f"R{patch.row + 1}C{patch.column + 1}"), para(patch.predicted_class),
                                   para(pct(patch.original_confidence), "number")] for patch in report.patch_scores],
                                 [width * .20, width * .50, width * .30])])
    document.build(story, onFirstPage=brand, onLaterPages=brand)
    return output.getvalue()


@router.post("/analysis/report", responses={200: {"content": {"application/pdf": {}}}}, response_class=Response)
def download_report(report: AnalysisReport, request: Request, actor=Depends(optional_staff)):
    store = staff_store(request)
    with store.connect() as db:
        owners = db.execute("""SELECT user_id FROM activity WHERE action='analysis_completed'
            AND resource=? AND status='success'""", (report.id,)).fetchall()
        if (owners or actor) and not any(actor and row["user_id"] == actor["id"] for row in owners):
            raise HTTPException(404, "Analysis not found in your workspace.")
        result = trusted_analysis(request, db, actor["id"], report.id) if actor else None
    if result is not None:
        recent = getattr(request.app.state, "recent_explanations", None)
        pending = recent.get((actor["id"], report.id)) if recent and "id" not in result else None
        report = trusted_report(result, report, pending)
    else:
        report = report.model_copy(update={"provenance": "legacy_browser_record" if actor else "browser_report",
                                           "source_sha256": None, "checkpoint_sha256": None, "verified_explanation": False})
    pdf = report_pdf(report)
    if actor:
        try:
            with store.connect(write=True) as db:
                if store.log("analysis_report_exported", actor, resource=report.id, db=db):
                    store.notify(db, actor["id"], "analysis_report_exported", "PDF report exported",
                                 "A PDF report was generated from your satellite analysis.")
        except sqlite3.Error:
            logger.exception("Could not record personal PDF export activity")
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="terrascope-analysis.pdf"', "Cache-Control": "no-store"})
