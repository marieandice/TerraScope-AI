"""Persistent, isolated storage for the TerraScope dataset workflow."""

from contextlib import contextmanager
import csv
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

import numpy as np
from PIL import Image

from .config import FRONTEND, ROOT, data_home
from .mysql_store import mysql_config, mysql_connection
from .studio_scope import patch_scope

TAXONOMY = json.loads((ROOT / "results/philippines/class_mapping.json").read_text(encoding="utf-8"))
ORIGINAL_CLASSES = tuple(TAXONOMY["original_classes"])
TRAINING_CLASSES = tuple(TAXONOMY["classes"])
REMAP = TAXONOMY["remap"]
STATUSES = ("Pending", "Accepted", "Uncertain", "Rejected", "Needs Further Review")
REVIEW_KEYS = ("human_verified_label", "remapped_landcover_label", "review_status", "reviewer", "human_confidence", "review_notes", "review_timestamp")
IMAGE_FIELDS = ("patch_id", "job", "filename", "path", "file_sha256", "pixel_sha256", "perceptual_hash",
                "byte_count", "latitude", "longitude", "geographic_bounds", "footprint", "created",
                "metadata", "candidate_label", "ai")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}\Z")


class StudioError(ValueError):
    pass


class StudioPaused(Exception):
    pass


class ReviewConflict(StudioError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def review_stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def safe_id(value):
    if not isinstance(value, str) or not SAFE_ID.fullmatch(value) or value.endswith("."):
        raise StudioError("A patch ID must be supplied exactly as recorded, using letters, numbers, dots, hyphens or underscores.")
    return value


def image_fingerprints(data):
    with Image.open(BytesIO(data)) as raster:
        if raster.size != (64, 64) or raster.format not in {"PNG", "JPEG", "TIFF"}:
            raise StudioError("The source must be a readable 64 × 64 PNG, JPEG or TIFF patch.")
        raster.load()
        if ("A" in raster.getbands() or "transparency" in raster.info) and raster.convert("RGBA").getchannel("A").getextrema()[0] != 255:
            raise StudioError("This image includes missing or transparent pixels.")
        rgb = raster.convert("RGB")
        gray = np.asarray(rgb.convert("L").resize((9, 8), Image.Resampling.LANCZOS))
        perceptual = np.packbits((gray[:, 1:] > gray[:, :-1]).reshape(-1)).tobytes().hex()
        return sha256(data).hexdigest(), sha256(rgb.tobytes()).hexdigest(), perceptual


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
 settings TEXT NOT NULL, started TEXT NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS blocks (
 job TEXT NOT NULL REFERENCES jobs(id), number INTEGER NOT NULL, spec TEXT NOT NULL,
 state TEXT NOT NULL, PRIMARY KEY(job, number)
);
CREATE TABLE IF NOT EXISTS items (
 job TEXT NOT NULL REFERENCES jobs(id), item TEXT NOT NULL, block_number INTEGER,
 geometry TEXT, state TEXT NOT NULL, reason TEXT, downloaded INTEGER NOT NULL DEFAULT 0, patch_id TEXT,
 PRIMARY KEY(job, item)
);
CREATE INDEX IF NOT EXISTS items_job_state ON items(job, state);
CREATE INDEX IF NOT EXISTS items_job_block_state ON items(job, block_number, state);
CREATE INDEX IF NOT EXISTS blocks_job_state ON blocks(job, state, number);
CREATE INDEX IF NOT EXISTS jobs_status_kind ON jobs(status, kind, started);
CREATE INDEX IF NOT EXISTS collection_jobs_started ON jobs(started DESC, id DESC) WHERE kind='collection';
CREATE TABLE IF NOT EXISTS collection_job_archive (
 job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE, archived_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS collection_progress_events (
 sequence INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
 item TEXT, state TEXT NOT NULL, patch_id TEXT
);
CREATE INDEX IF NOT EXISTS collection_progress_events_job ON collection_progress_events(job,sequence);
CREATE TRIGGER IF NOT EXISTS collection_patch_queued AFTER INSERT ON items
WHEN (SELECT kind FROM jobs WHERE id=NEW.job)='collection'
BEGIN
 INSERT INTO collection_progress_events(job,item,state,patch_id) VALUES(NEW.job,NEW.item,NEW.state,NEW.patch_id);
END;
CREATE TRIGGER IF NOT EXISTS collection_patch_progress AFTER UPDATE OF state,downloaded ON items
WHEN (OLD.state<>NEW.state OR (NEW.state='working' AND OLD.downloaded<>NEW.downloaded))
 AND (SELECT kind FROM jobs WHERE id=NEW.job)='collection'
BEGIN
 INSERT INTO collection_progress_events(job,item,state,patch_id) VALUES(NEW.job,NEW.item,
    CASE WHEN NEW.state='working' AND NEW.downloaded=1 THEN 'downloaded' ELSE NEW.state END,NEW.patch_id);
END;
CREATE TRIGGER IF NOT EXISTS collection_status_progress AFTER UPDATE OF status ON jobs
WHEN NEW.kind='collection' AND OLD.status<>NEW.status
BEGIN
 INSERT INTO collection_progress_events(job,state) VALUES(NEW.id,NEW.status);
END;
CREATE TABLE IF NOT EXISTS patches (
 patch_id TEXT PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id), filename TEXT NOT NULL, path TEXT NOT NULL,
 file_sha256 TEXT NOT NULL, pixel_sha256 TEXT NOT NULL UNIQUE, perceptual_hash TEXT NOT NULL, byte_count INTEGER NOT NULL,
 latitude REAL, longitude REAL, geographic_bounds TEXT, footprint TEXT, created TEXT NOT NULL,
 metadata TEXT NOT NULL, candidate_label TEXT, ai TEXT,
 human_verified_label TEXT, remapped_landcover_label TEXT, review_status TEXT NOT NULL DEFAULT 'Pending',
 reviewer TEXT, human_confidence REAL, review_notes TEXT, review_timestamp TEXT
);
CREATE INDEX IF NOT EXISTS patches_latitude ON patches(latitude,longitude);
CREATE INDEX IF NOT EXISTS patches_job_status ON patches(job, review_status);
CREATE INDEX IF NOT EXISTS patches_created ON patches(created DESC,patch_id);
CREATE INDEX IF NOT EXISTS patches_status_created ON patches(review_status,created DESC,patch_id);
CREATE INDEX IF NOT EXISTS patches_job_created ON patches(job,created DESC,patch_id);
CREATE INDEX IF NOT EXISTS patches_human_label ON patches(human_verified_label,review_status);
CREATE INDEX IF NOT EXISTS patches_candidate ON patches(candidate_label,created DESC,patch_id);
CREATE INDEX IF NOT EXISTS patches_reviewer ON patches(reviewer,created DESC,patch_id);
CREATE INDEX IF NOT EXISTS patches_ai_confidence ON patches(json_extract(ai,'$.confidence'));
CREATE INDEX IF NOT EXISTS patches_ai_review_queue ON patches(
 json_extract(ai,'$.model_id'),json_extract(ai,'$.model_version'),json_extract(ai,'$.label'),json_extract(ai,'$.confidence'));
CREATE TABLE IF NOT EXISTS patch_location_keys(
 id INTEGER PRIMARY KEY, patch_id TEXT NOT NULL UNIQUE REFERENCES patches(patch_id) ON DELETE CASCADE
);
CREATE VIRTUAL TABLE IF NOT EXISTS patch_locations USING rtree(patch_row,west,east,south,north);
CREATE TRIGGER IF NOT EXISTS patch_locations_insert AFTER INSERT ON patches
WHEN NEW.latitude IS NOT NULL AND NEW.longitude IS NOT NULL BEGIN
 INSERT INTO patch_location_keys(patch_id) VALUES(NEW.patch_id);
 INSERT INTO patch_locations SELECT id,NEW.longitude,NEW.longitude,NEW.latitude,NEW.latitude
 FROM patch_location_keys WHERE patch_id=NEW.patch_id;
END;
CREATE TRIGGER IF NOT EXISTS patch_locations_update AFTER UPDATE OF latitude,longitude ON patches BEGIN
 DELETE FROM patch_locations WHERE patch_row=(SELECT id FROM patch_location_keys WHERE patch_id=OLD.patch_id);
 INSERT OR IGNORE INTO patch_location_keys(patch_id) SELECT NEW.patch_id WHERE NEW.latitude IS NOT NULL AND NEW.longitude IS NOT NULL;
 INSERT INTO patch_locations SELECT id,NEW.longitude,NEW.longitude,NEW.latitude,NEW.latitude
 FROM patch_location_keys WHERE patch_id=NEW.patch_id AND NEW.latitude IS NOT NULL AND NEW.longitude IS NOT NULL;
END;
CREATE TRIGGER IF NOT EXISTS patch_locations_delete BEFORE DELETE ON patches BEGIN
 DELETE FROM patch_locations WHERE patch_row=(SELECT id FROM patch_location_keys WHERE patch_id=OLD.patch_id);
END;
CREATE TABLE IF NOT EXISTS review_events (
 id INTEGER PRIMARY KEY, actor TEXT NOT NULL, logged TEXT NOT NULL, changes TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS studio_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS split_runs (
 taxonomy TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, assignments TEXT NOT NULL, report TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dataset_revision (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL);
INSERT OR IGNORE INTO dataset_revision VALUES(1,0);
CREATE TABLE IF NOT EXISTS split_versions (taxonomy TEXT PRIMARY KEY, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS split_members (
 taxonomy TEXT NOT NULL, patch_id TEXT NOT NULL REFERENCES patches(patch_id) ON DELETE CASCADE, split TEXT NOT NULL,
 PRIMARY KEY(taxonomy, patch_id)
);
CREATE INDEX IF NOT EXISTS split_members_lookup ON split_members(taxonomy,split,patch_id);
CREATE TRIGGER IF NOT EXISTS verified_insert AFTER INSERT ON patches
WHEN NEW.review_status='Accepted' AND NEW.human_verified_label IS NOT NULL BEGIN
 UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
END;
CREATE TRIGGER IF NOT EXISTS verified_update AFTER UPDATE OF review_status,human_verified_label,remapped_landcover_label,
 review_timestamp,metadata,footprint,pixel_sha256,latitude,longitude ON patches
WHEN (OLD.review_status='Accepted' AND OLD.human_verified_label IS NOT NULL)
 OR (NEW.review_status='Accepted' AND NEW.human_verified_label IS NOT NULL) BEGIN
 UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
END;
CREATE TRIGGER IF NOT EXISTS verified_delete AFTER DELETE ON patches
WHEN OLD.review_status='Accepted' AND OLD.human_verified_label IS NOT NULL BEGIN
 UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
END;
CREATE TABLE IF NOT EXISTS review_members(
 event INTEGER NOT NULL REFERENCES review_events(id) ON DELETE CASCADE, patch_id TEXT NOT NULL,
 PRIMARY KEY(patch_id,event)
);
CREATE TABLE IF NOT EXISTS review_abandoned(
 event INTEGER PRIMARY KEY REFERENCES review_events(id) ON DELETE CASCADE
);
CREATE TRIGGER IF NOT EXISTS review_index_insert AFTER INSERT ON review_events BEGIN
 INSERT INTO review_members SELECT NEW.id,json_extract(value,'$.patch_id') FROM json_each(NEW.changes);
END;
CREATE TABLE IF NOT EXISTS job_results(
 job TEXT PRIMARY KEY REFERENCES jobs(id), payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS single_label_annotations (
 patch_id TEXT PRIMARY KEY REFERENCES patches(patch_id) ON DELETE CASCADE,
 human_verified_label TEXT, remapped_landcover_label TEXT, review_status TEXT NOT NULL,
 reviewer TEXT, human_confidence REAL, review_notes TEXT, review_timestamp TEXT
);
CREATE INDEX IF NOT EXISTS single_annotations_status ON single_label_annotations(review_status,patch_id);
CREATE INDEX IF NOT EXISTS single_annotations_class ON single_label_annotations(human_verified_label,review_status);
CREATE INDEX IF NOT EXISTS single_annotations_reviewer ON single_label_annotations(reviewer,patch_id);
CREATE VIEW IF NOT EXISTS single_review_patches AS
 SELECT {image_fields}, {review_fields},
 coalesce(a.review_status,'Pending') AS review_status
 FROM patches AS p LEFT JOIN single_label_annotations AS a USING(patch_id);
CREATE TABLE IF NOT EXISTS single_label_test_patches (
 patch_id TEXT PRIMARY KEY REFERENCES patches(patch_id)
);
CREATE TABLE IF NOT EXISTS frozen_release_patches (
 pixel_sha256 TEXT PRIMARY KEY, split TEXT NOT NULL CHECK(split IN ('train','validation','test'))
);
CREATE TABLE IF NOT EXISTS research_contributions (
 patch_id TEXT PRIMARY KEY REFERENCES patches(patch_id), owner_id TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'staged'
    CHECK(status IN ('staged','submitted','approved','rejected','further_review')),
 updated_at TEXT NOT NULL, decided_by TEXT, decision_note TEXT
);
CREATE INDEX IF NOT EXISTS research_contribution_owner ON research_contributions(owner_id,status,updated_at DESC);
CREATE INDEX IF NOT EXISTS research_contribution_pending ON research_contributions(status,updated_at,patch_id);
CREATE TABLE IF NOT EXISTS contribution_outbox (
 id TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_owner_lookup ON jobs(json_extract(settings,'$.requested_by'),kind,started DESC);
CREATE TRIGGER IF NOT EXISTS stage_research_patch AFTER INSERT ON patches
WHEN EXISTS(SELECT 1 FROM jobs j WHERE j.id=NEW.job AND json_extract(j.settings,'$.research_contribution')=1)
BEGIN
 INSERT INTO research_contributions(patch_id,owner_id,updated_at)
 SELECT NEW.patch_id,json_extract(settings,'$.requested_by'),NEW.created FROM jobs WHERE id=NEW.job;
END;
CREATE TRIGGER IF NOT EXISTS single_annotations_insert AFTER INSERT ON single_label_annotations
WHEN NEW.review_status='Accepted' AND NEW.human_verified_label IS NOT NULL BEGIN
 UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
END;
CREATE TRIGGER IF NOT EXISTS single_annotations_update AFTER UPDATE ON single_label_annotations
WHEN (OLD.review_status='Accepted' AND OLD.human_verified_label IS NOT NULL)
 OR (NEW.review_status='Accepted' AND NEW.human_verified_label IS NOT NULL) BEGIN
 UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
END;
CREATE TRIGGER IF NOT EXISTS single_annotations_delete AFTER DELETE ON single_label_annotations
WHEN OLD.review_status='Accepted' AND OLD.human_verified_label IS NOT NULL BEGIN
 UPDATE dataset_revision SET revision=revision+1 WHERE id=1;
END;
CREATE UNIQUE INDEX IF NOT EXISTS jobs_inflight_request ON jobs(json_extract(settings,'$.request_key'))
 WHERE status IN ('running','paused') AND json_extract(settings,'$.request_key') IS NOT NULL;
CREATE TABLE IF NOT EXISTS offline_review_exports (
 id TEXT PRIMARY KEY REFERENCES jobs(id), reviewer TEXT NOT NULL, filename TEXT NOT NULL,
 created TEXT NOT NULL, assigned INTEGER NOT NULL, patch_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS offline_review_patches (
 batch TEXT NOT NULL REFERENCES offline_review_exports(id), patch_id TEXT NOT NULL REFERENCES patches(patch_id),
 version TEXT NOT NULL, released INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(batch,patch_id)
);
CREATE INDEX IF NOT EXISTS offline_patch_assignments ON offline_review_patches(patch_id,batch);
CREATE TABLE IF NOT EXISTS offline_review_imports (
 id TEXT PRIMARY KEY, filename TEXT NOT NULL, reviewer TEXT NOT NULL, created TEXT NOT NULL,
 state TEXT NOT NULL, rows TEXT NOT NULL, counts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS review_followups (
 patch_id TEXT PRIMARY KEY REFERENCES patches(patch_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS word_review_events (
 batch TEXT NOT NULL REFERENCES offline_review_imports(id), patch_id TEXT NOT NULL REFERENCES patches(patch_id),
 event INTEGER NOT NULL UNIQUE REFERENCES review_events(id), PRIMARY KEY(batch,patch_id)
);
""".replace("{image_fields}", ",".join(f"p.{field}" for field in IMAGE_FIELDS)).replace(
    "{review_fields}", ",".join(f"a.{field}" for field in REVIEW_KEYS if field != "review_status"))


class StudioStore:
    def __init__(self, root=None, *, initialize=True):
        self.mysql = mysql_config() if root is None else None
        self.root = Path(root or os.getenv("TERRASCOPE_DATASET_DIR") or data_home() / "datasets").expanduser().resolve()
        if self.root.is_relative_to(FRONTEND.resolve()):
            raise ValueError("Dataset Studio storage must be outside the public frontend directory.")
        self.db = self.root / "studio.sqlite3"
        if not initialize:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        if self.mysql:
            with self.connect() as db:
                db.execute("SELECT id FROM write_lock WHERE id=1").fetchone()
            return
        with self.connect() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)
        with self.connect(write=True) as connection:
            if not any(row["name"] == "actor_id" for row in connection.execute("PRAGMA table_info(review_events)")):
                connection.execute("ALTER TABLE review_events ADD COLUMN actor_id TEXT")
            connection.execute("CREATE INDEX IF NOT EXISTS review_events_actor ON review_events(actor_id,id DESC)")
            self.migrate_single_reviews(connection)
            self.remove_legacy_review_mode(connection)
            self.prepare_research_contributions(connection)
            indexed = connection.execute("SELECT 1 FROM studio_settings WHERE key='review_index_v1'").fetchone()
            if not indexed:
                connection.execute("""INSERT OR IGNORE INTO review_members
                    SELECT review_events.id,json_extract(value,'$.patch_id') FROM review_events,json_each(changes)""")
                connection.execute("INSERT INTO studio_settings VALUES('review_index_v1','true')")
            if not connection.execute("SELECT 1 FROM studio_settings WHERE key='spatial_index_v1'").fetchone():
                connection.execute("""INSERT OR IGNORE INTO patch_location_keys(patch_id)
                    SELECT patch_id FROM patches WHERE latitude IS NOT NULL AND longitude IS NOT NULL""")
                connection.execute("""INSERT OR REPLACE INTO patch_locations
                    SELECT id,longitude,longitude,latitude,latitude FROM patches JOIN patch_location_keys USING(patch_id)
                    WHERE latitude IS NOT NULL AND longitude IS NOT NULL""")
                connection.execute("INSERT INTO studio_settings VALUES('spatial_index_v1','true')")

    def prepare_research_contributions(self, db):
        columns = {row["name"] for row in db.execute("PRAGMA table_info(offline_review_imports)")}
        if "owner_id" not in columns:
            db.execute("ALTER TABLE offline_review_imports ADD COLUMN owner_id TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS offline_import_owner ON offline_review_imports(owner_id,created DESC)")
        if not db.execute("SELECT 1 FROM studio_settings WHERE key='research_staging_revision_v1'").fetchone():
            for operation, references, patch in (
                ("insert", ("NEW",), "NEW"), ("update", ("OLD", "NEW"), "NEW"), ("delete", ("OLD",), "OLD")
            ):
                db.execute(f"DROP TRIGGER single_annotations_{operation}")
                changed = " OR ".join(f"({row}.review_status='Accepted' AND {row}.human_verified_label IS NOT NULL)" for row in references)
                db.execute(f"""CREATE TRIGGER single_annotations_{operation} AFTER {operation} ON single_label_annotations
                    WHEN ({changed}) AND NOT EXISTS(SELECT 1 FROM research_contributions WHERE patch_id={patch}.patch_id)
                    BEGIN UPDATE dataset_revision SET revision=revision+1 WHERE id=1; END""")
            db.execute("INSERT INTO studio_settings VALUES('research_staging_revision_v1','true')")
        if db.execute("SELECT 1 FROM studio_settings WHERE key='frozen_review_index_v1'").fetchone():
            return
        release = ROOT / "results" / "philippines"
        try:
            raw = (release / "frozen_review_index.csv").read_bytes()
            expected = json.loads((release / "release.json").read_text(encoding="utf-8"))["frozen_review_index_sha256"]
        except (OSError, KeyError, ValueError):
            return
        if sha256(raw).hexdigest() == expected:
            records = csv.reader(raw.decode("ascii").splitlines())
            db.executemany("INSERT OR IGNORE INTO frozen_release_patches VALUES(?,?)", records)
            db.execute("INSERT INTO studio_settings VALUES('frozen_review_index_v1','true')")

    def migrate_single_reviews(self, db):
        if db.execute("SELECT 1 FROM studio_settings WHERE key='separate_single_reviews_v1'").fetchone():
            return
        fields = ",".join(REVIEW_KEYS)
        touched = " OR ".join(f"{key} IS NOT NULL" for key in REVIEW_KEYS if key != "review_status")
        if db.execute("SELECT 1 FROM patches LIMIT 1").fetchone():
            backup = self.root / ("before-review-separation-" + uuid4().hex + ".sqlite3")
            self.backup_database(backup)
        revision = db.execute("SELECT revision FROM dataset_revision WHERE id=1").fetchone()[0]
        db.execute(f"""INSERT INTO single_label_annotations(patch_id,{fields})
                    SELECT patch_id,{fields} FROM patches WHERE review_status!='Pending' OR {touched}""")
        db.execute("UPDATE dataset_revision SET revision=? WHERE id=1", (revision,))
        db.execute("""INSERT OR IGNORE INTO single_label_test_patches
            SELECT patches.patch_id FROM split_runs,json_each(split_runs.assignments)
            JOIN patches ON patches.patch_id=json_each.key
            WHERE json_extract(json_each.value,'$.geographic_split')='test'""")
        db.execute("INSERT INTO studio_settings VALUES('separate_single_reviews_v1','true')")
        db.execute("""CREATE TRIGGER IF NOT EXISTS frozen_legacy_single_reviews
            BEFORE UPDATE OF """ + fields + """ ON patches BEGIN
            SELECT RAISE(ABORT,'Legacy review columns are read-only. Start the updated TerraScope server.');
            END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS frozen_legacy_single_imports
            BEFORE INSERT ON patches WHEN NEW.review_status!='Pending' OR """ +
            " OR ".join(f"NEW.{key} IS NOT NULL" for key in REVIEW_KEYS if key!="review_status") + """ BEGIN
            SELECT RAISE(ABORT,'Legacy review columns are read-only. Start the updated TerraScope server.');
            END""")

    def remove_legacy_review_mode(self, db):
        if db.execute("SELECT 1 FROM studio_settings WHERE key='primary_review_only_v1'").fetchone():
            return
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "multilabel_annotations" in tables:
            db.execute("PRAGMA secure_delete=ON")
            archived = self.root / f"before-primary-review-{uuid4().hex}.sqlite3"
            self.backup_database(archived)
            db.execute("""INSERT OR IGNORE INTO review_followups
                SELECT a.patch_id FROM single_label_annotations AS a JOIN multilabel_annotations AS m USING(patch_id)
                WHERE a.review_status='Accepted' AND m.ml_status='Accepted'
                AND a.human_verified_label IS NOT coalesce(m.ml_primary,json_extract(m.ml_present,'$[0]'))""")
            if "primary_from_multilabel" in {row["name"] for row in db.execute("PRAGMA table_info(single_review_patches)")}:
                if db.execute("SELECT 1 FROM single_review_patches WHERE primary_from_multilabel LIMIT 1").fetchone():
                    db.execute("UPDATE dataset_revision SET revision=revision+1 WHERE id=1")
                db.execute("DROP VIEW single_review_patches")
                db.execute(f"""CREATE VIEW single_review_patches AS
                    SELECT {','.join(f'p.{field}' for field in IMAGE_FIELDS)},
                    {','.join(f'a.{field}' for field in REVIEW_KEYS if field!='review_status')},
                    coalesce(a.review_status,'Pending') AS review_status
                    FROM patches AS p LEFT JOIN single_label_annotations AS a USING(patch_id)""")
            db.execute("INSERT OR IGNORE INTO single_label_test_patches SELECT patch_id FROM multilabel_test_patches")
            for trigger in ("shared_primary_insert","shared_primary_update","shared_primary_delete",
                            "shared_primary_override_insert","shared_primary_override_delete"):
                db.execute(f"DROP TRIGGER IF EXISTS {trigger}")
            for table in ("multilabel_events","multilabel_splits","multilabel_test_patches",
                          "multilabel_revision","published_primary_reviews","multilabel_annotations"):
                db.execute(f"DROP TABLE IF EXISTS {table}")
            for row in db.execute("SELECT id,changes FROM review_events WHERE instr(changes,'before_from_multilabel')>0").fetchall():
                changes = json.loads(row["changes"])
                for change in changes:
                    if change.pop("before_from_multilabel",False):
                        change["restore_pending"] = True
                db.execute("UPDATE review_events SET changes=? WHERE id=?",(encode(changes),row["id"]))
            db.execute("UPDATE offline_review_imports SET rows='[]',state='archived'")
            db.execute("DELETE FROM offline_review_patches")
            db.execute("DELETE FROM offline_review_exports")
            old_jobs = """SELECT id FROM jobs WHERE kind IN ('split','export') AND
                (json_extract(settings,'$.multilabel')=1 OR (json_extract(settings,'$.offline_review')=1
                                                            AND json_extract(settings,'$.primary_review') IS NULL))"""
            for table in ("job_results","items","blocks"):
                db.execute(f"DELETE FROM {table} WHERE job IN ({old_jobs})")
            db.execute(f"DELETE FROM jobs WHERE id IN ({old_jobs})")
            db.execute("DELETE FROM studio_settings WHERE key IN ('shared_primary_reviews_v1','offline_reviews_v1')")
        db.execute("INSERT INTO studio_settings VALUES('primary_review_only_v1','true')")

    @contextmanager
    def connect(self, write=False):
        if self.mysql:
            with mysql_connection(self.mysql, "studio", write=write) as db:
                yield db
            return
        connection = sqlite3.connect(self.db, timeout=20)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    def patch_path(self, record):
        path = (self.root / record["path"]).resolve()
        if not path.is_relative_to(self.root):
            raise StudioError("Stored patch path is invalid.")
        return path

    def create_job(self, name, kind, settings, blocks=(), *, active_limit=None, owner_limit=None):
        job = uuid4().hex
        stamp = now()
        with self.connect(write=True) as db:
            key = settings.get("request_key")
            if key:
                existing = db.execute("""SELECT id FROM jobs WHERE status IN ('running','paused')
                    AND json_extract(settings,'$.request_key')=?""", (key,)).fetchone()
                if existing:
                    return existing["id"]
            if active_limit is not None and db.execute("SELECT count(*) FROM jobs WHERE status='running'").fetchone()[0] >= active_limit:
                return None
            if owner_limit is not None and db.execute("""SELECT count(*) FROM jobs
                WHERE status IN ('running','paused') AND kind=? AND json_extract(settings,'$.requested_by')=?""",
                    (kind,settings["requested_by"])).fetchone()[0] >= owner_limit:
                return None
            db.execute("INSERT INTO jobs VALUES (?,?,?,?,?,?,?)", (job, name, kind, "running", encode(settings), stamp, stamp))
            db.executemany("INSERT INTO blocks VALUES (?,?,?,?)",
                           ((job, number, encode(block), "pending") for number, block in enumerate(blocks)))
            db.executemany("INSERT INTO items(job,item,block_number,geometry,state) VALUES(?,?,?,?,?)",
                           ((job, patch["key"], number, encode(patch.get("footprint")), "pending")
                            for number, block in enumerate(blocks) for patch in block["patches"]))
        return job

    def backup_database(self, destination):
        with self.connect() as source:
            target = sqlite3.connect(destination)
            try:
                source.backup(target)
                if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                    raise StudioError("The backup database failed its integrity check.")
            finally:
                target.close()

    def store_patch(self, db, job, record, data, fingerprints, review=None):
        patch_id = safe_id(record["patch_id"])
        filename = record["filename"]
        if not isinstance(filename, str) or not SAFE_ID.fullmatch(filename) or filename.endswith("."):
            raise StudioError("The original image filename is not a safe basename.")
        file_hash, pixel_hash, perceptual = fingerprints
        existing = db.execute("SELECT patch_id FROM patches WHERE patch_id=? OR pixel_sha256=?", (patch_id, pixel_hash)).fetchone()
        if existing:
            return False, f"Matches existing patch {existing['patch_id']} by ID or decoded RGB pixels."
        extension = Path(filename).suffix.lower()
        relative = Path("collections") / job / "original_images" / (sha256(patch_id.encode()).hexdigest() + extension)
        destination = self.root / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + "." + uuid4().hex + ".tmp")
        try:
            temporary.write_bytes(data)
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        fields = {
            "patch_id": patch_id, "job": job, "filename": filename, "path": relative.as_posix(),
            "file_sha256": file_hash, "pixel_sha256": pixel_hash, "perceptual_hash": perceptual, "byte_count": len(data),
            "latitude": record.get("latitude"), "longitude": record.get("longitude"),
            "geographic_bounds": encode(record.get("geographic_bounds")), "footprint": encode(record.get("footprint")),
            "created": now(), "metadata": encode(record), "candidate_label": record.get("candidate_label"),
        }
        names = ",".join(fields)
        parameters = ",".join("?" for _ in fields)
        db.execute(f"INSERT INTO patches ({names}) VALUES ({parameters})", tuple(fields.values()))
        if review:
            update_review(db, patch_id, review)
        return True, None

    def change_reviews(self, ids, actor, action, fields, *, actor_id=None, private_owner=None):
        if not ids or len(ids) > 500 or len(set(ids)) != len(ids):
            raise StudioError("Select between 1 and 500 different patches.")
        if not isinstance(actor, str) or not actor.strip() or len(actor) > 80:
            raise StudioError("Enter the name of the person confirming this review.")
        actor = actor.strip()
        with self.connect(write=True) as db:
            placeholders = ",".join("?" for _ in ids)
            policy, scope_args = patch_scope(private_owner, editable=True)
            records = {row["patch_id"]: row for row in db.execute(
                f"""SELECT patch_id,candidate_label,ai,{','.join(REVIEW_KEYS)} FROM single_review_patches p
                    WHERE patch_id IN ({placeholders}) AND {policy}""", [*ids,*scope_args])}
            changes = []
            for identifier in ids:
                record = records.get(identifier)
                if record is None:
                    raise StudioError(f"Unknown patch {identifier}.")
                if fields.get("pending_only") and record["review_status"] != "Pending":
                    raise StudioError(f"Patch {identifier} already has a review. Refresh the pending list and select again.")
                expected = fields.get("expected_reviews")
                if expected is not None and (
                    identifier not in expected or expected[identifier] != record["review_timestamp"]
                ):
                    raise ReviewConflict(f"Patch {identifier} changed during review. Refresh and inspect its latest label.")
                if expected is None and fields.get("require_review_version") and record["review_status"] != "Pending":
                    latest = db.execute("""SELECT actor_id FROM review_members m JOIN review_events e ON m.event=e.id
                        WHERE m.patch_id=? AND e.undone=0 ORDER BY e.id DESC LIMIT 1""", (identifier,)).fetchone()
                    if not latest or latest["actor_id"] != actor_id:
                        raise ReviewConflict("Refresh the patch and review its latest label before changing it.")
                if private_owner and not db.execute("SELECT 1 FROM research_contributions WHERE patch_id=?", (identifier,)).fetchone():
                    latest = db.execute("""SELECT e.actor_id FROM review_members m JOIN review_events e ON m.event=e.id
                        WHERE m.patch_id=? AND e.undone=0 ORDER BY e.id DESC LIMIT 1""", (identifier,)).fetchone()
                    if latest and latest["actor_id"] and latest["actor_id"] != private_owner:
                        raise ReviewConflict("An administrator must review changes to another person's shared annotation.")
                before = {key: record[key] for key in REVIEW_KEYS}
                suggestion = json.loads(record["ai"]) if record["ai"] else {}
                after = {**before, "reviewer": actor, "review_timestamp": review_stamp()}
                if action == "accept_ai":
                    options = [original for original, mapped in REMAP.items() if mapped == suggestion.get("label")]
                    if len(options) != 1:
                        raise StudioError(f"Choose an original ten-class label for {identifier}. Broad AI suggestions need a manual choice.")
                    after.update(human_verified_label=options[0], review_status="Accepted")
                elif action == "review":
                    status = fields.get("review_status")
                    if status not in STATUSES:
                        raise StudioError("Choose a valid review status.")
                    label = fields.get("human_verified_label")
                    if status == "Accepted" and label not in ORIGINAL_CLASSES:
                        raise StudioError("An accepted patch requires one of the ten original classes.")
                    after.update(human_verified_label=label if status == "Accepted" else None, review_status=status)
                elif action != "edit":
                    raise StudioError("Unknown review action.")
                if "review_notes" in fields:
                    notes = fields["review_notes"]
                    if not isinstance(notes, str) or len(notes) > 4000:
                        raise StudioError("Review notes may contain up to 4,000 characters.")
                    after["review_notes"] = notes
                if "human_confidence" in fields:
                    confidence = fields["human_confidence"]
                    if confidence is not None and (type(confidence) not in (float, int) or not 0 <= confidence <= 1):
                        raise StudioError("Human review confidence must be between 0 and 100 percent.")
                    after["human_confidence"] = confidence
                after["remapped_landcover_label"] = REMAP.get(after["human_verified_label"])
                update_review(db, identifier, after)
                changes.append({"patch_id": identifier, "before": before, "after": after,
                                "candidate_label": record["candidate_label"], "ai_suggested_label": suggestion.get("label")})
                db.execute("DELETE FROM review_followups WHERE patch_id=?", (identifier,))
            db.execute("INSERT OR IGNORE INTO review_abandoned SELECT id FROM review_events WHERE undone=1 AND actor_id IS ?", (actor_id,))
            db.execute("INSERT INTO review_events(actor,logged,changes,actor_id) VALUES(?,?,?,?)", (actor, now(), encode(changes), actor_id))
        return changes

    def undo_redo(self, redo=False, *, actor_id=None, private_owner=None):
        with self.connect(write=True) as db:
            command = "ASC" if redo else "DESC"
            event = db.execute(f"""SELECT * FROM review_events WHERE undone=? AND actor_id IS ?
                AND NOT EXISTS(SELECT 1 FROM review_abandoned WHERE event=review_events.id)
                ORDER BY id {command} LIMIT 1""", (int(redo), actor_id)).fetchone()
            if event is None:
                raise StudioError("There is no review action to redo." if redo else "There is no review action to undo.")
            changes = json.loads(event["changes"])
            for change in changes:
                if actor_id:
                    fields = ",".join(REVIEW_KEYS)
                    policy, args = patch_scope(private_owner, editable=True)
                    row = db.execute(f"SELECT {fields} FROM single_review_patches p WHERE patch_id=? AND {policy}",
                                     (change["patch_id"],*args)).fetchone()
                    expected = change["before" if redo else "after"]
                    if not row or dict(row) != expected:
                        raise StudioError("This patch has a newer review. Refresh the queue and inspect its history.")
                if not redo and change.get("restore_pending"):
                    db.execute("DELETE FROM single_label_annotations WHERE patch_id=?", (change["patch_id"],))
                else:
                    update_review(db, change["patch_id"], change["after" if redo else "before"])
            db.execute("UPDATE review_events SET undone=? WHERE id=?", (int(not redo), event["id"]))
        return len(changes)


def update_review(db, identifier, fields):
    values = [fields[key] for key in REVIEW_KEYS]
    if fields["review_status"] == "Pending" and all(fields[key] is None for key in REVIEW_KEYS if key != "review_status"):
        db.execute("DELETE FROM single_label_annotations WHERE patch_id=?", (identifier,))
        return
    assignments = ",".join(f"{key}=excluded.{key}" for key in REVIEW_KEYS)
    db.execute(f"""INSERT INTO single_label_annotations(patch_id,{','.join(REVIEW_KEYS)})
        VALUES ({','.join('?' for _ in range(len(values)+1))})
        ON CONFLICT(patch_id) DO UPDATE SET {assignments}""", (identifier, *values))


def image_metadata(data):
    annotation_keys = {*REVIEW_KEYS, "reviewed_eurosat_label", "original_eurosat_label", "reviewed_by",
                       "studio_review_status", "verification_status", "is_ground_truth", "training_label",
                       "class_index", "annotation_mode", "annotation_complete", "present_original",
                       "present_remapped", "absent_original", "uncertain_original", "unknown_training_classes",
                       "target_vector", "known_label_mask", "primary_class"}
    return {key:value for key,value in data.items()
            if key not in annotation_keys and not key.startswith(("target_", "known_", "ml_"))}


def public_patch(record):
    data = dict(record)
    for key in ("metadata", "geographic_bounds", "footprint", "ai"):
        data[key] = json.loads(data[key]) if data.get(key) else None
    if data["metadata"]:
        data["metadata"] = image_metadata(data["metadata"])
    data["collection_id"] = data.pop("job")
    data.pop("path")
    return data
