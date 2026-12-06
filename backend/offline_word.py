"""Editable Word batches and a bounded, patch-ID-based reader."""

from io import BytesIO
from pathlib import PurePosixPath
import re
from zipfile import BadZipFile, ZipFile

from PIL import Image
from xml.etree.ElementTree import ParseError

from .studio_store import ORIGINAL_CLASSES, StudioError

BATCH_FIELD = "Primary review batch ID"
FIELDS = ("Patch ID", "Primary classification", "Status")
MAX_UPLOAD = 64 * 1024**2
MAX_DOCUMENT = 16 * 1024**2
MAX_XML = 4 * 1024**2
MAX_DOCUMENTS = 200
MAX_ROWS = 20000
WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DENSE_LAYOUTS = {20: (5,24), 30: (6,18), 40: (8,17), 50: (10,15)}


def create_document(store, batch, rows, settings, part, total_parts, offset=0):
    from docx import Document
    from docx.enum.section import WD_ORIENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Mm, Pt, RGBColor

    document = Document()
    section = document.sections[0]
    size = settings["per_page"]
    dense = size in DENSE_LAYOUTS
    margin = 12 if dense else 15
    page_width = 420 if dense else 210
    if dense:
        section.orientation = WD_ORIENT.LANDSCAPE
    section.page_width, section.page_height = Mm(page_width), Mm(297)
    section.left_margin = section.right_margin = Mm(margin)
    section.top_margin = section.bottom_margin = Mm(margin)
    section.footer_distance = Mm(7)
    styles = document.styles
    styles["Normal"].font.name = "Calibri"
    styles["Normal"].font.size = Pt(10)
    styles["Normal"].paragraph_format.space_after = Pt(3)
    styles["Title"].font.name = "Calibri"
    styles["Title"].font.color.rgb = RGBColor.from_string("000000")
    styles["Title"].font.size = Pt(27)
    styles["Heading 2"].font.color.rgb = RGBColor.from_string("000000")
    if dense:
        card_style = styles.add_style("Review card", styles["Normal"].type)
        card_style.font.name = "Calibri"
        card_style.font.size = Pt(8)
        card_style.paragraph_format.space_before = Pt(0)
        card_style.paragraph_format.space_after = Pt(0)
    title_format = styles["Title"].paragraph_format
    title_format.space_after = Pt(12)
    properties = styles["Title"].element.get_or_add_pPr()
    border = properties.find(qn("w:pBdr"))
    if border is not None:
        properties.remove(border)

    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    footer.add_run(f"TerraScope AI  ·  Document {part} of {total_parts}  ·  Page ").font.size = Pt(9)
    page_field = OxmlElement("w:fldSimple")
    page_field.set(qn("w:instr"), "PAGE")
    footer._p.append(page_field)

    document.add_paragraph("TerraScope AI Offline Land Cover Review",style="Title")
    document.add_paragraph(f"{BATCH_FIELD}: {batch}")
    document.add_paragraph(f"Reviewer: {settings['reviewer']}")
    document.add_paragraph(f"Document {part} of {total_parts} · Images {offset+1}–{offset+len(rows)}")
    document.add_paragraph("Enter one primary class name or number for each image. Keep every patch ID unchanged. "
                           "Leave untouched cards blank. Mark ambiguous patches Uncertain or Further Review.")
    document.add_paragraph("Status choices are Pending, Verified, Uncertain, Rejected, Further Review, and Skipped.")
    if settings["guide"]:
        document.add_heading("Class reference",level=2)
        for start in (0,5):
            document.add_paragraph("   ·   ".join(f"{(i+1)%10} {ORIGINAL_CLASSES[i]}" for i in range(start,start+5)))
    document.add_paragraph("Example   Forest   or   2")
    if dense and settings["include_previous"]:
        document.add_paragraph("Previous reviews use the same numeric class shortcuts as the editable fields.")

    if dense:
        columns, image_width = DENSE_LAYOUTS[size]
    else:
        columns = settings.get("columns") or (1 if size==1 else 2)
        image_width = {1:108,2:65,3:42,4:44,5:28,6:28}[size]
        if columns == 2:
            image_width = min(image_width,72)
        elif size == 2:
            image_width = 52
    compact = (size+columns-1)//columns >= 3
    if compact and not dense:
        image_width = min(image_width,26)
    card_width = Mm((page_width-2*margin)/columns)

    def field(cell, label, value=""):
        paragraph = cell.add_paragraph()
        paragraph.add_run(f"{label}: ").bold = True
        paragraph.add_run(value)

    for start in range(0,len(rows),size):
        page = rows[start:start+size]
        page_heading = document.add_paragraph()
        page_heading.paragraph_format.page_break_before = True
        page_heading.paragraph_format.keep_with_next = True
        page_heading.paragraph_format.space_after = Pt(6)
        page_heading.add_run(f"Images {offset+start+1:03d}–{offset+start+len(page):03d}").bold = True
        table = document.add_table(rows=(len(page)+columns-1)//columns, cols=columns)
        table.autofit = False
        for column in table.columns:
            column.width = card_width
        borders = OxmlElement("w:tblBorders")
        padding = OxmlElement("w:tblCellMar")
        for edge in ("top","left","bottom","right","insideH","insideV"):
            border = OxmlElement(f"w:{edge}")
            for key,value in (("val","single"),("sz","6"),("color","D9D9D9")):
                border.set(qn(f"w:{key}"),value)
            borders.append(border)
            if not edge.startswith("inside"):
                cell_margin = OxmlElement(f"w:{edge}")
                cell_margin.set(qn("w:w"),"42" if dense else "80" if compact else "125")
                cell_margin.set(qn("w:type"),"dxa")
                padding.append(cell_margin)
        table._tbl.tblPr.append(borders)
        table._tbl.tblPr.append(padding)
        for row in table.rows:
            row._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            for cell in row.cells:
                cell.width = card_width
        for i, record in enumerate(page):
            cell = table.cell(i//columns,i%columns)
            cell.paragraphs[0].add_run(f"Image No. {offset+start+i+1:03d}").bold = True
            picture = cell.add_paragraph()
            with Image.open(store.patch_path(record)) as original, BytesIO() as embedded:
                original.convert("RGB").save(embedded,format="PNG")
                picture.add_run().add_picture(embedded,width=Mm(image_width))
            field(cell,FIELDS[0],record["patch_id"])
            field(cell,FIELDS[1])
            field(cell,FIELDS[2],"Pending")
            if settings["coordinates"] and record["latitude"] is not None and record["longitude"] is not None:
                field(cell,"GPS" if dense else "Coordinates",f"{record['latitude']:.6f}, {record['longitude']:.6f}")
            if settings["include_ai"] and record["ai"]:
                field(cell,"AI" if dense else "Model reference",record["ai"].get("label",""))
            if settings["include_previous"] and record["previous"]:
                previous = record["previous"]
                label = previous["human_verified_label"]
                value = str((ORIGINAL_CLASSES.index(label)+1)%10) if dense and label in ORIGINAL_CLASSES else label
                field(cell,"Previous review",value or previous["review_status"])
            if dense:
                for index, paragraph in enumerate(cell.paragraphs):
                    paragraph.style = card_style
                    if index != 1:
                        paragraph.paragraph_format.line_spacing = Pt(9)
            elif compact:
                for paragraph in cell.paragraphs:
                    paragraph.paragraph_format.space_after = Pt(1)
                    paragraph.paragraph_format.line_spacing = 1
                    for run in paragraph.runs:
                        run.font.size = Pt(8 if dense else 9)
    output = BytesIO()
    document.save(output)
    return output.getvalue()


def safe_archive(archive):
    entries = archive.infolist()
    names = set()
    for entry in entries:
        name = entry.filename
        path = PurePosixPath(name)
        if (not name or "\\" in name or path.is_absolute() or ".." in path.parts
                or any(":" in part for part in path.parts) or entry.flag_bits & 1
                or (entry.external_attr >> 16) & 0o170000 == 0o120000
                or name.casefold() in names):
            raise StudioError("The archive contains an unsafe, encrypted, or duplicate entry.")
        names.add(name.casefold())
    return entries


def parse_document(raw, source):
    from defusedxml.ElementTree import fromstring

    with ZipFile(BytesIO(raw)) as document:
        entries = safe_archive(document)
        if len(entries)>1000 or sum(entry.file_size for entry in entries)>64*1024**2:
            raise StudioError("The Word document has too many embedded files or is too large.")
        try:
            member = document.getinfo("word/document.xml")
        except KeyError as error:
            raise StudioError("This file is missing the editable Word document.") from error
        if member.file_size > MAX_XML:
            raise StudioError("The Word document contains too much text.")
        root = fromstring(document.read(member))
    body = root.find(WORD_NS+"body")
    if body is None:
        raise StudioError("The Word document has no review content.")

    def read_fields(paragraphs, names):
        values = {}
        errors = []
        for paragraph in paragraphs:
            text = "".join(
                node.text or "" if node.tag == WORD_NS+"t" else "\n"
                for node in paragraph.iter() if node.tag in (WORD_NS+"t", WORD_NS+"br")
            ).strip()
            key, separator, value = text.partition(":")
            field = names.get(key.strip().casefold()) if separator else None
            if field:
                if field in values:
                    errors.append(f"Repeated field {field}.")
                values[field] = value.strip()
        return values,errors

    header, _ = read_fields(body.findall(WORD_NS+"p"),{BATCH_FIELD.casefold():BATCH_FIELD})
    batch = header.get(BATCH_FIELD,"")
    if not re.fullmatch("[a-f0-9]{32}",batch):
        raise StudioError("Export a new Word review batch from this Dataset Studio. Older templates cannot be imported as primary-class reviews.")
    keys = {field.casefold():field for field in FIELDS}
    rows = []
    for table in body.findall(WORD_NS+"tbl"):
        for cell in table.iter(WORD_NS+"tc"):
            paragraphs = cell.findall(WORD_NS+"p")
            values,errors = read_fields(paragraphs,keys)
            if not values and not any(p.find(".//"+WORD_NS+"drawing") is not None for p in paragraphs):
                continue
            if not values.get(FIELDS[0]):
                errors.append("Missing patch ID.")
            if FIELDS[1] not in values:
                errors.append("Missing Primary classification field.")
            rows.append({"batch":batch,"source":source,"patch_id":values.get(FIELDS[0],""),
                         "label":values.get(FIELDS[1],""),"status":values.get(FIELDS[2],""),
                         "errors":errors})
    return rows


def read_submission(raw, filename):
    try:
        from defusedxml.common import DefusedXmlException
    except ImportError as error:
        raise StudioError("Install the Dataset Studio dependencies before importing Word reviews.") from error

    extension = PurePosixPath(filename.replace("\\","/")).suffix.lower()
    if extension not in (".docx",".zip") or not raw or len(raw)>MAX_UPLOAD:
        raise StudioError("Upload a Word DOCX or ZIP of Word documents up to 64 MB.")
    try:
        if extension==".docx":
            if len(raw)>MAX_DOCUMENT:
                raise StudioError("Each Word document must be 16 MB or smaller.")
            rows = parse_document(raw,filename)
        else:
            with ZipFile(BytesIO(raw)) as archive:
                members = [entry for entry in safe_archive(archive) if not entry.is_dir()]
                documents = [entry for entry in members if PurePosixPath(entry.filename).suffix.lower()==".docx"]
                if (not documents or len(documents)>MAX_DOCUMENTS or len(members)>MAX_DOCUMENTS+1
                        or any(entry.file_size>MAX_DOCUMENT for entry in members)
                        or sum(entry.file_size for entry in members)>MAX_UPLOAD
                        or any(entry not in documents and entry.filename!="review_manifest.json" for entry in members)):
                    raise StudioError("The ZIP must contain completed Word documents and may include the Studio review manifest.")
                rows = []
                for entry in documents:
                    rows.extend(parse_document(archive.read(entry),entry.filename))
                    if len(rows)>MAX_ROWS:
                        raise StudioError("Split the upload into review batches of up to 20,000 patches.")
        if not 0 < len(rows) <= MAX_ROWS:
            raise StudioError("The upload must contain between 1 and 20,000 Word review cards.")
        return rows
    except (BadZipFile,DefusedXmlException,ParseError,RuntimeError,NotImplementedError) as error:
        raise StudioError("The file is not a readable TerraScope Word review batch.") from error
