"""Export manifests, validate review previews, and apply confirmed reviews."""

from collections import Counter
from hashlib import sha256
import json
import re
from uuid import uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from pydantic import BaseModel, Field, model_validator
from typing import Literal

from .offline_word import DENSE_LAYOUTS, create_document, MIME
from .studio_queue import ASSIGNMENT, QueueFilters, build_review_queue
from .studio_store import ORIGINAL_CLASSES, REMAP, REVIEW_KEYS, SAFE_ID, StudioError, StudioPaused, encode, now, review_stamp, update_review
from .studio_scope import patch_scope

STATUSES = {"":"Accepted", "pending":"Accepted", "verified":"Accepted", "accepted":"Accepted",
            "uncertain":"Uncertain", "rejected":"Rejected", "further review":"Needs Further Review",
            "needs further review":"Needs Further Review", "skipped":"Skipped"}
CLASS_WORDS = {label.casefold():label for label in ORIGINAL_CLASSES}
CLASS_WORDS.update({str((index+1)%10):label for index,label in enumerate(ORIGINAL_CLASSES)})


class ExportOptions(BaseModel):
    reviewer: str = Field(min_length=1,max_length=80)
    filename: str = Field(default="TerraScope Word Review",min_length=1,max_length=100)
    quantity: int | None = Field(default=25,ge=1,le=20000)
    per_page: int = 4
    columns: Literal[1,2] | None = None
    status: Literal["unreviewed","Pending","Uncertain","Needs Further Review","Accepted","all"] = "unreviewed"
    collection: str = Field(default="",max_length=160)
    location: str = Field(default="",max_length=160)
    ai_class: str = Field(default="",max_length=80)
    ids: list[str] = Field(default_factory=list,max_length=20000)
    coordinates: bool = False
    include_ai: bool = False
    include_previous: bool = False
    guide: bool = True
    assign: bool = False
    include_assigned: bool = False
    reexport: str | None = None
    queue: QueueFilters | None = None

    @model_validator(mode="after")
    def validate_options(self):
        self.reviewer = self.reviewer.strip()
        self.filename = re.sub(r"\.(docx|zip)$","",self.filename.strip(),flags=re.I).rstrip(" .")
        if not self.reviewer or not re.fullmatch(r"[\w ()-][\w .()-]*",self.filename):
            raise ValueError("Enter a reviewer and a filename using letters, numbers, spaces, or hyphens.")
        if any(not SAFE_ID.fullmatch(identifier) for identifier in self.ids) or len(set(self.ids))!=len(self.ids):
            raise ValueError("Use distinct, valid patch IDs.")
        if self.per_page in DENSE_LAYOUTS:
            if self.columns is not None:
                raise ValueError("Layouts with 20, 30, 40, or 50 images set the column count automatically.")
        elif not 1 <= self.per_page <= 6:
            raise ValueError("Choose 1 to 6, 20, 30, 40, or 50 images per page.")
        elif self.columns == 1 and self.per_page > 3:
            raise ValueError("Use two columns to fit more than three images per page.")
        return self


class Decision(BaseModel):
    number: int = Field(ge=0)
    label: str | None = Field(default=None,max_length=400)
    status: str | None = Field(default=None,max_length=40)
    resolution: Literal["keep","accept","further"] = "accept"
    version: str | None = Field(default=None,max_length=64)


class Confirmation(BaseModel):
    all_valid: bool = True
    decisions: list[Decision] = Field(default_factory=list,max_length=20000)


def version_of(annotation, sequence):
    return sha256(encode([annotation,sequence]).encode()).hexdigest()


def batch_rows(db, settings):
    owner = settings.get("researcher_scope")
    policy, values = patch_scope(owner, own_only=bool(owner), editable=True)
    clauses = [policy]
    queue = settings.get("queue")
    if settings["reexport"]:
        clauses.append("EXISTS(SELECT 1 FROM offline_review_patches WHERE batch=? AND patch_id=p.patch_id)")
        values.append(settings["reexport"])
    else:
        status = settings["status"]
        if not queue and status=="unreviewed":
            clauses.append("p.review_status IN ('Pending','Uncertain','Needs Further Review')")
        elif not queue and status!="all":
            clauses.append("p.review_status=?")
            values.append(status)
        if not settings["include_assigned"]:
            clauses.append("NOT " + ASSIGNMENT)
    if settings["ids"]:
        clauses.append("p.patch_id IN (SELECT value FROM json_each(?))")
        values.append(encode(settings["ids"]))
    limit = settings["quantity"] or 20001
    if queue is not None:
        query = build_review_queue(db,QueueFilters.model_validate(queue),settings.get("model_version"),
                                   extra=clauses,extra_arguments=values)
        return db.execute(f"""SELECT p.*,(SELECT max(event) FROM review_members WHERE patch_id=p.patch_id) AS sequence
            FROM {query.source} ORDER BY {query.ordering} LIMIT ?""",
            (*query.arguments,*query.order_arguments,limit)).fetchall()
    if settings["collection"]:
        clauses.append("p.job=?")
        values.append(settings["collection"])
    if settings["location"]:
        clauses.append("instr(lower(coalesce(json_extract(p.metadata,'$.seed_area'),json_extract(p.metadata,'$.site'),'')),lower(?))>0")
        values.append(settings["location"])
    if settings["ai_class"]:
        clauses.append("""(json_extract(p.ai,'$.label')=? OR
            EXISTS(SELECT 1 FROM json_each(p.ai,'$.compatible_labels') WHERE value=?))""")
        values.extend((settings["ai_class"],settings["ai_class"]))
    query = " AND ".join(clauses) if clauses else "1"
    return db.execute(f"""SELECT p.*,
        (SELECT max(event) FROM review_members WHERE patch_id=p.patch_id) AS sequence
        FROM single_review_patches AS p
        WHERE {query} ORDER BY p.created DESC,p.patch_id LIMIT ?""",(*values,limit)).fetchall()


def review_values(row):
    return {key:row[key] for key in REVIEW_KEYS}



def export_batch(store, job, settings, progress):
    with store.connect() as db:
        rows = batch_rows(db,settings)
    if not rows:
        raise StudioError("No patches match the export filters. Check assignments or select other patches.")
    if len(rows)>20000:
        raise StudioError("Export up to 20,000 patches in one batch. Filter by collection or choose a smaller quantity.")
    cards, manifest = [], {}
    for row in rows:
        previous = review_values(row)
        cards.append({**dict(row),"previous":previous if previous["review_status"]!="Pending" or previous["reviewer"] else None,"ai":json.loads(row["ai"]) if row["ai"] else None})
        manifest[row["patch_id"]] = version_of(previous,row["sequence"])
    directory = store.root / "exports"
    directory.mkdir(exist_ok=True)
    total = (len(rows)+99)//100
    stem = settings["filename"]
    filename = stem + (".zip" if total>1 else ".docx")
    path = directory / f"offline-review-{job}{'.zip' if total>1 else '.docx'}"
    temporary = directory / f".offline-review-{job}.tmp"
    try:
        progress("Building Word review cards",0,len(cards))
        if total==1:
            temporary.write_bytes(create_document(store,job,cards,settings,1,1))
        else:
            with ZipFile(temporary,"w",ZIP_DEFLATED) as archive:
                for offset in range(0,len(cards),100):
                    part = offset//100+1
                    archive.writestr(f"{stem} {part:03d}.docx",create_document(store,job,cards[offset:offset+100],settings,part,total,offset))
                    progress("Building Word review cards",min(len(cards),offset+100),len(cards))
                archive.writestr("review_manifest.json",encode({"batch":job,"patches":manifest}))
        progress("Saving Word review batch",len(cards),len(cards))
        with store.connect(write=True) as db:
            status = db.execute("SELECT status FROM jobs WHERE id=?", (job,)).fetchone()[0]
            if status=="paused":
                raise StudioPaused
            if status!="running":
                raise StudioError("The export was cancelled.")
            temporary.replace(path)
            db.execute("INSERT OR REPLACE INTO offline_review_exports VALUES(?,?,?,?,?,?)",
                       (job,settings["reviewer"],filename,now(),int(settings["assign"]),len(cards)))
            db.execute("DELETE FROM offline_review_patches WHERE batch=?",(job,))
            db.executemany("INSERT INTO offline_review_patches(batch,patch_id,version) VALUES(?,?,?)",
                           ((job,patch,version) for patch,version in manifest.items()))
    finally:
        temporary.unlink(missing_ok=True)
    return path,filename,("application/zip" if total>1 else MIME)


def primary_class(text):
    tokens = [token.strip() for token in re.split(r"[,;/\n+&|]+",text) if token.strip()]
    if not tokens:
        return None, None
    if len(tokens)!=1:
        return None,"Enter one primary classification."
    key = re.sub(r"[\s_-]+","",tokens[0]).casefold()
    label = CLASS_WORDS.get(key)
    return label,None if label else "Unknown class. Use one original class name or shortcut."


def live_annotations(db, identifiers):
    return {row["patch_id"]:(review_values(row),row["sequence"]) for row in db.execute("""
        SELECT p.*,(SELECT max(event) FROM review_members WHERE patch_id=p.patch_id) AS sequence
        FROM single_review_patches AS p WHERE p.patch_id IN (SELECT value FROM json_each(?))""",
        (encode(sorted(identifiers)),))}


def assess(row, current, reviewer, decision=None):
    raw = row["raw"]
    previous,sequence = current.get(raw["patch_id"],(None,None))
    version = version_of(previous,sequence)
    fields = {**raw}
    if decision is not None:
        fields.update(decision.model_dump(exclude_none=True,include={"label","status"}))
    status = STATUSES.get(fields["status"].strip().casefold())
    label,problem = primary_class(fields["label"])
    errors = list(row["errors"])
    if problem:
        errors.append(problem)
    if status is None:
        errors.append("Unknown review status.")
    if status=="Accepted" and not label:
        if not problem and fields["status"].strip().casefold() in ("verified","accepted"):
            errors.append("A verified review needs one primary classification.")
        status = "Pending"
    conflict = bool(row["export_version"] and version!=row["export_version"])
    annotation = None
    if not errors and previous is not None and status not in ("Pending","Skipped"):
        approved = label if status=="Accepted" else None
        annotation = {**previous,"review_status":status,"human_verified_label":approved,
                      "remapped_landcover_label":REMAP.get(approved),"reviewer":reviewer}
    return {**fields,"number":row["number"],"matched":row["matched"],"original":label,
            "remapped":REMAP.get(label),"previous":previous,"version":version,"proposed":status,
            "conflict":conflict,"problems":errors,"valid":annotation is not None and not conflict,"annotation":annotation}


def preview_new(db, rows, filename, reviewer, *, owner=None):
    ids = Counter(row["patch_id"] for row in rows)
    current = live_annotations(db,ids)
    manifests = {(row["batch"],row["patch_id"]):row["version"] for row in db.execute("""
        SELECT batch,patch_id,version FROM offline_review_patches
        JOIN jobs j ON j.id=batch WHERE batch IN (SELECT value FROM json_each(?))
        AND (? IS NULL OR json_extract(j.settings,'$.requested_by')=?)""",(encode(sorted({row["batch"] for row in rows})),owner,owner))}
    if not manifests:
        raise StudioError("No export batch in this upload belongs to this Dataset Studio.")
    checked = []
    for number,raw in enumerate(rows):
        patch = raw["patch_id"]
        errors = [*raw["errors"]]
        matched = patch in current
        version = manifests.get((raw["batch"],patch))
        if owner and version is None:
            raise StudioError("Use your own Word export for every submitted patch.")
        if not matched:
            errors.append("Patch ID is missing or unknown.")
        elif not version:
            errors.append("This patch ID was not in its export batch.")
        if patch and ids[patch]>1:
            errors.append("Duplicate patch ID in this upload. Keep one card before re-uploading.")
        checked.append({"raw":raw,"number":number,"matched":matched,"export_version":version,"errors":errors})
    identifier = uuid4().hex
    assessed = [assess(row,current,reviewer) for row in checked]
    db.execute("INSERT INTO offline_review_imports(id,filename,reviewer,created,state,rows,counts,owner_id) VALUES(?,?,?,?,?,?,?,?)",
               (identifier,filename,reviewer,now(),"preview",encode(checked),encode(tally(assessed)),owner))
    return identifier


def tally(rows):
    counts = Counter({"valid":0,"invalid":0,"conflicting":0,"pending":0,"skipped":0})
    for row in rows:
        key = ("invalid" if row["problems"] else "conflicting" if row["conflict"] else "valid" if row["valid"]
               else "skipped" if row["proposed"]=="Skipped" else "pending")
        counts[key] += 1
    return dict(counts)


def get_import(db, identifier):
    row = db.execute("SELECT * FROM offline_review_imports WHERE id=?", (identifier,)).fetchone()
    if row is None:
        raise StudioError("Import batch not found.")
    return {**dict(row),"rows":json.loads(row["rows"]),"counts":json.loads(row["counts"])}


def review_batch(db, identifier, confirmation, *, actor_id=None, owner=None):
    batch = get_import(db,identifier)
    if batch["state"]!="preview":
        raise StudioError("This preview has already been closed.")
    decisions = {item.number:item for item in confirmation.decisions}
    if len(decisions)!=len(confirmation.decisions) or any(number>=len(batch["rows"]) for number in decisions):
        raise StudioError("The selected review rows are invalid.")
    current = live_annotations(db,{row["raw"]["patch_id"] for row in batch["rows"]})
    applied = skipped = 0
    previews = []
    for record in batch["rows"]:
        decision = decisions.get(record["number"])
        row = assess(record,current,batch["reviewer"],decision)
        previews.append(row)
        selected = decision is not None and decision.resolution!="keep" or decision is None and confirmation.all_valid
        if not selected or record["errors"]:
            skipped += 1
            continue
        if decision is not None and decision.version != row["version"]:
            raise StudioError("A selected review changed while this preview was open. Refresh the preview and resolve the conflict again.")
        annotation = row["annotation"]
        if decision and decision.resolution=="further":
            annotation = {**row["previous"],"human_verified_label":None,"remapped_landcover_label":None,
                          "review_status":"Needs Further Review","reviewer":batch["reviewer"]}
        elif row["conflict"] and not decision:
            annotation = None
        elif decision and row["problems"]:
            raise StudioError(f"Correct the selected review for {row['patch_id']} or deselect it. {' '.join(row['problems'])}")
        if annotation is None:
            skipped += 1
            continue
        patch_id = row["patch_id"]
        if owner:
            require_editable_contribution(db, patch_id, owner)
        annotation["review_timestamp"] = review_stamp()
        update_review(db,patch_id,annotation)
        db.execute("DELETE FROM review_followups WHERE patch_id=?",(patch_id,))
        change = {"patch_id":patch_id,"before":row["previous"],"after":annotation}
        if not applied:
            db.execute("INSERT OR IGNORE INTO review_abandoned SELECT id FROM review_events WHERE undone=1 AND actor_id IS ?", (actor_id,))
        event = db.execute("INSERT INTO review_events(actor,logged,changes,actor_id) VALUES(?,?,?,?)",
                           (batch["reviewer"],annotation["review_timestamp"],encode([change]),actor_id)).lastrowid
        db.execute("INSERT INTO word_review_events VALUES(?,?,?)",(identifier,patch_id,event))
        db.execute("UPDATE offline_review_patches SET released=1 WHERE patch_id=?",(patch_id,))
        applied += 1
    counts = {**tally(previews),"imported":applied,"skipped":skipped}
    db.execute("UPDATE offline_review_imports SET state='applied',counts=? WHERE id=?",(encode(counts),identifier))
    return counts


def require_editable_contribution(db, patch_id, owner):
    if not db.execute("""SELECT 1 FROM research_contributions
        WHERE patch_id=? AND owner_id=? AND status IN ('staged','rejected','further_review')""",(patch_id,owner)).fetchone():
        raise StudioError("A patch was submitted or approved. Ask an administrator to reopen it before editing.")


def undo_batch(db, identifier, *, owner=None):
    batch = get_import(db,identifier)
    if batch["state"] not in ("applied","partially undone"):
        raise StudioError("Only an applied import can be undone.")
    undone = later = 0
    for event in db.execute("""SELECT w.patch_id,r.id,r.changes FROM word_review_events AS w
        JOIN review_events AS r ON r.id=w.event WHERE w.batch=? AND r.undone=0 AND NOT EXISTS
        (SELECT 1 FROM review_abandoned WHERE event=r.id) ORDER BY r.id DESC""",(identifier,)).fetchall():
        if owner:
            require_editable_contribution(db,event["patch_id"],owner)
        if db.execute("""SELECT 1 FROM review_members AS m JOIN review_events AS r ON r.id=m.event
            WHERE m.patch_id=? AND r.id>? AND r.undone=0 AND NOT EXISTS
            (SELECT 1 FROM review_abandoned WHERE event=r.id)""",(event["patch_id"],event["id"])).fetchone():
            later += 1
            continue
        update_review(db,event["patch_id"],json.loads(event["changes"])[0]["before"])
        db.execute("UPDATE review_events SET undone=1 WHERE id=?",(event["id"],))
        db.execute("INSERT INTO review_abandoned VALUES(?)",(event["id"],))
        undone += 1
    counts = {**batch["counts"],"undone":batch["counts"].get("undone",0)+undone,"later_edits":later}
    db.execute("UPDATE offline_review_imports SET state=?,counts=? WHERE id=?",
               ("partially undone" if later else "undone",encode(counts),identifier))
    return counts
