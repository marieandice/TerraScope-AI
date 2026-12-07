"""Query stored predictions for human review and matching Word exports."""

from dataclasses import dataclass
import re
from threading import Lock
from time import monotonic
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from .config import PHILIPPINE_MODEL_ID
from .studio_split import SPLITS, split_details
from .studio_store import STATUSES, TRAINING_CLASSES, StudioError, encode


AI_CLASS = "json_extract(ai,'$.label')"
AI_SCORE = "json_extract(ai,'$.confidence')"
CURRENT_MODEL = "json_extract(ai,'$.model_id')=? AND json_extract(ai,'$.model_version')=?"
GROUP = """coalesce(nullif(trim(json_extract(metadata,'$.geographic_group')),''),
    nullif(trim(json_extract(metadata,'$.geo_group')),''),
    nullif(trim(json_extract(metadata,'$.geographic_component')),''),
    nullif(trim(json_extract(metadata,'$.seed_area')),''),nullif(trim(json_extract(metadata,'$.site')),''),
    CASE WHEN latitude IS NOT NULL AND longitude IS NOT NULL
        THEN printf('Grid %.1f, %.1f',round(latitude,1),round(longitude,1)) END)"""
CONFIDENCE_BANDS = {"very_high":(.9,1), "high":(.8,.9), "moderate":(.7,.8), "low":(.5,.7), "very_low":(0,.5)}


class Filters(BaseModel):
    label: str | None = None
    collection: str | None = None
    status: str | None = None
    reviewer: str | None = None
    region: str | None = None
    split: str | None = None
    min_confidence: float | None = Field(default=None, ge=0, le=1)
    from_date: str | None = None
    to_date: str | None = None


class QueueFilters(Filters):
    candidate: str = ""
    ai_class: str = ""
    ai_classes: str = Field(default="", max_length=120)
    ai_match: Literal["top1","top3","any"] = "top1"
    ai_band: Literal["","very_high","high","moderate","low","very_low","custom"] = ""
    ai_min: float | None = Field(default=None, ge=0, le=1)
    ai_max: float | None = Field(default=None, ge=0, le=1)
    queue_mode: Literal["manual","balance","geography"] = "manual"
    geo_group: str = Field(default="", max_length=160)
    search: str = Field(default="", max_length=160)
    disagreement: bool = False
    needs_review: bool = False
    sort: Literal["newest","oldest","confidence","low","selected","random","priority",
                  "quality","location","diversity","shortage","word"] = "newest"
    seed: int = Field(default=73, ge=1, le=1000000000)
    word_batch: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")

    @property
    def selected_classes(self):
        return tuple(dict.fromkeys(value.strip() for value in self.ai_classes.split(",") if value.strip())) or (
            (self.ai_class,) if self.ai_class else ()
        )

    @model_validator(mode="after")
    def validate_queue(self):
        if set(self.selected_classes).difference(TRAINING_CLASSES):
            raise ValueError("Choose classes from the eight-class AI taxonomy.")
        if self.ai_min is not None and self.ai_max is not None and self.ai_min>self.ai_max:
            raise ValueError("Minimum AI confidence must be at or below the maximum.")
        if self.split and self.split not in SPLITS:
            raise ValueError("Choose a valid geographic split.")
        return self


class ReviewTargets(BaseModel):
    default: int = Field(default=100, ge=1, le=100000)
    overrides: dict[str,int] = Field(default_factory=dict, max_length=8)

    @model_validator(mode="after")
    def validate_targets(self):
        if set(self.overrides).difference(TRAINING_CLASSES) or any(not 1<=value<=100000 for value in self.overrides.values()):
            raise ValueError("Enter targets between 1 and 100,000 for the eight training classes.")
        return self


def review_targets(db):
    row = db.execute("SELECT value FROM studio_settings WHERE key='review_targets'").fetchone()
    if row:
        return ReviewTargets.model_validate_json(row[0])
    old = db.execute("SELECT value FROM studio_settings WHERE key='class_target'").fetchone()
    return ReviewTargets(default=int(old[0]) if old else 100)


def current_prediction(version):
    if not version:
        return "0", []
    return CURRENT_MODEL, [PHILIPPINE_MODEL_ID,version]


def basic_filters(filters, candidate="", ai_class="", search="", disagreement=False):
    predicates, arguments = [], []
    pairs = [("candidate_label",candidate),("job",filters.collection),(AI_CLASS,ai_class),
             ("human_verified_label",filters.label),("review_status",filters.status),("reviewer",filters.reviewer)]
    for column,value in pairs:
        if value:
            predicates.append(f"{column}=?")
            arguments.append(value)
    if filters.region:
        predicates.append("instr(lower(coalesce(json_extract(metadata,'$.seed_area'),json_extract(metadata,'$.site'),'')),lower(?))>0")
        arguments.append(filters.region)
    if disagreement:
        predicates.append("""((review_status='Accepted' AND remapped_landcover_label IS NOT NULL
            AND json_extract(ai,'$.label')<>remapped_landcover_label)
            OR (review_status<>'Accepted' AND json_extract(ai,'$.agreement')=0))""")
    if search:
        predicates.append("instr(lower(patch_id),lower(?))>0")
        arguments.append(search)
    for value,operator in ((filters.from_date,">="),(filters.to_date,"<=")):
        if value:
            predicates.append(f"substr(created,1,10){operator}?")
            arguments.append(value)
    if filters.min_confidence is not None:
        predicates.append("human_confidence>=?")
        arguments.append(filters.min_confidence)
    if filters.split and filters.split not in SPLITS:
        raise StudioError("Choose a valid geographic split.")
    return predicates,arguments


def split_predicate(db, split):
    assignments,_ = split_details(db,"original")
    if assignments and db.execute("SELECT 1 FROM split_versions WHERE taxonomy='original'").fetchone():
        return "patch_id IN (SELECT patch_id FROM split_members WHERE taxonomy='original' AND split=?)",[split]
    return "patch_id IN (SELECT value FROM json_each(?))",[
        encode([key for key,item in assignments.items() if item["geographic_split"]==split])
    ]


FOLLOWUP = "EXISTS(SELECT 1 FROM review_followups f WHERE f.patch_id=p.patch_id)"
ASSIGNMENT = """EXISTS(SELECT 1 FROM offline_review_patches q JOIN offline_review_exports e ON e.id=q.batch
                       WHERE q.patch_id=p.patch_id AND q.released=0 AND e.assigned=1)"""


@dataclass
class ReviewQueue:
    source: str
    arguments: list
    ordering: str
    order_arguments: list
    word_batch: bool


def build_review_queue(db, filters, version, *, extra=(), extra_arguments=()):
    status = "Pending" if filters.queue_mode=="balance" and not filters.status else filters.status
    basic = filters.model_copy(update={"status":status})
    conditions,args = basic_filters(basic, filters.candidate, search=filters.search, disagreement=filters.disagreement)
    source = "single_review_patches AS p"
    group = review_group_sql(db)
    word = bool(filters.word_batch)
    if word:
        source = """(SELECT p.*,w.event AS word_order FROM single_review_patches p JOIN word_review_events w
             ON w.patch_id=p.patch_id JOIN review_events r ON r.id=w.event
             WHERE w.batch=? AND r.undone=0 AND NOT EXISTS(SELECT 1 FROM review_abandoned WHERE event=w.event)) AS p"""
        args.insert(0,filters.word_batch)
    if filters.split:
        clause,values = split_predicate(db,filters.split)
        conditions.append(clause)
        args.extend(values)
    if filters.geo_group:
        group_name = filters.geo_group.strip()
        coordinates = re.fullmatch(r"(?:grid\s*)?([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)", group_name, re.IGNORECASE)
        if coordinates:
            group_name = f"Grid {float(coordinates[1]):.1f}, {float(coordinates[2]):.1f}"
        conditions.append(f"trim(({group}))=? COLLATE NOCASE")
        args.append(group_name)
    if filters.needs_review:
        conditions.append(FOLLOWUP)
    selected = filters.selected_classes
    condition,current_args = current_prediction(version)
    if selected or filters.ai_band or filters.ai_min is not None or filters.ai_max is not None or filters.queue_mode=="balance" or filters.disagreement:
        conditions.append(f"({condition})")
        args.extend(current_args)
    if filters.queue_mode=="balance":
        conditions.append(f"{AI_CLASS} IN (SELECT value FROM json_each(?))")
        args.append(encode(TRAINING_CLASSES))
    if selected:
        if filters.ai_match=="top3":
            conditions.append(f"""({AI_CLASS} IN (SELECT value FROM json_each(?))
                OR EXISTS(SELECT 1 FROM json_each(ai,'$.top_three') AS score WHERE score.key<3
                AND json_extract(score.value,'$.class_name') IN (SELECT value FROM json_each(?))))""")
            args.extend([encode(selected)]*2)
        else:
            conditions.append(f"{AI_CLASS} IN (SELECT value FROM json_each(?))")
            args.append(encode(selected))
    if filters.ai_band in CONFIDENCE_BANDS:
        low,high = CONFIDENCE_BANDS[filters.ai_band]
        conditions.append(f"{AI_SCORE}>=? AND {AI_SCORE}{'<=' if high==1 else '<'}?")
        args.extend((low,high))
    else:
        for value,operator in ((filters.ai_min,">="),(filters.ai_max,"<=")):
            if value is not None:
                conditions.append(f"{AI_SCORE}{operator}?")
                args.append(value)
    conditions.extend(extra)
    args.extend(extra_arguments)
    scores = "CASE WHEN ("+condition+") THEN " + AI_SCORE + " END"
    sort_args = []
    if filters.sort=="selected" and selected:
        scores = f"""CASE WHEN ({condition}) THEN coalesce(
            (SELECT max(json_extract(value,'$.confidence'))
             FROM json_each(coalesce(json_extract(ai,'$.probabilities'),json_extract(ai,'$.top_three')))
             WHERE json_extract(value,'$.class_name') IN (SELECT value FROM json_each(?))),
            CASE WHEN {AI_CLASS} IN (SELECT value FROM json_each(?)) THEN {AI_SCORE} END) END"""
    sorts = {"newest":"created DESC","oldest":"created ASC","confidence":scores+" DESC NULLS LAST",
             "low":scores+" ASC NULLS LAST","selected":scores+" DESC NULLS LAST",
             "priority":"CASE WHEN json_extract(ai,'$.agreement')=0 THEN 0 WHEN json_extract(ai,'$.priority')='Low' THEN 1 ELSE 2 END",
             "quality":"json_extract(metadata,'$.quality_score') DESC",
             "location":"latitude,longitude","word":"word_order" if word else "created DESC"}
    if filters.sort in ("confidence","low","selected"):
        sort_args = [*current_args]
        if filters.sort=="selected" and selected:
            sort_args.extend([encode(selected)]*2)
    if filters.sort=="random":
        # SQLite builds always support hex and integer arithmetic.
        sorts["random"] = "((length(patch_id)*2654435761 + (SELECT rowid FROM patches WHERE patch_id=p.patch_id)*? + ?) & 2147483647)"
        sort_args = [filters.seed*2+1103515245,filters.seed*1013904223]
    ordering = sorts.get(filters.sort,"created DESC")
    geographic = review_group_sql(db, "p")
    if filters.queue_mode=="geography" or filters.sort=="diversity":
        source += f""" LEFT JOIN (SELECT ({group}) AS verified_area,count(*) AS area_total
            FROM single_review_patches WHERE review_status='Accepted' GROUP BY 1) AS area_counts
            ON area_counts.verified_area=({geographic})"""
        ordering = f"""(({group}) IS NULL),row_number() OVER (PARTITION BY ({group}) ORDER BY {ordering},patch_id),
                       coalesce(area_counts.area_total,0),({group})"""
    elif filters.queue_mode=="balance" or filters.sort=="shortage":
        targets = review_targets(db)
        quotas = {name:targets.overrides.get(name,targets.default) for name in TRAINING_CLASSES}
        target_class = "json_extract(p.ai,'$.label')"
        source += f""" LEFT JOIN (
            SELECT remapped_landcover_label AS verified_class, count(*) AS class_total
            FROM single_label_annotations WHERE review_status='Accepted' GROUP BY 1) AS class_counts
            ON class_counts.verified_class={target_class}
            LEFT JOIN (SELECT remapped_landcover_label AS area_class,({group}) AS class_area,count(*) AS area_class_total
            FROM single_review_patches WHERE review_status='Accepted' GROUP BY 1,2) AS area_classes
            ON area_classes.area_class={target_class} AND area_classes.class_area=({geographic})"""
        gap = f"max(0,coalesce(json_extract(?,'$.'||{AI_CLASS}),0)-coalesce(class_counts.class_total,0))"
        ordering = f"""{gap} DESC,({group}) IS NULL,
                       row_number() OVER (PARTITION BY {AI_CLASS},({group}) ORDER BY {ordering},patch_id),
                       coalesce(area_classes.area_class_total,0),({group})"""
        sort_args.insert(0,encode(quotas))
    if conditions:
        source += " WHERE " + " AND ".join(conditions)
    return ReviewQueue(source,args,ordering+",p.patch_id",sort_args,word)


def review_group_sql(db, alias=None):
    if getattr(db, "is_mysql", False):
        return f"{alias}.review_geography" if alias else "review_geography"
    if not alias:
        return GROUP
    return GROUP.replace("metadata",f"{alias}.metadata").replace("latitude",f"{alias}.latitude").replace("longitude",f"{alias}.longitude")


_statistics_lock = Lock()
_statistics_cache = {}


def invalidate_review_statistics(store):
    with _statistics_lock:
        for key in tuple(_statistics_cache):
            if key[0]==store.db:
                del _statistics_cache[key]


def review_statistics(db, store, version, refresh=False, *, owner=None):
    from .studio_scope import patch_scope

    key = (store.db,version,owner)
    now = monotonic()
    with _statistics_lock:
        cached = _statistics_cache.get(key)
        if cached and not refresh and now<cached[0]:
            return cached[1]
    current,args = current_prediction(version)
    group = review_group_sql(db)
    scope, scope_args = patch_scope(owner,alias="single_review_patches")
    targets = review_targets(db)
    predicted = {row["label"]:dict(row) for row in db.execute(f"""SELECT {AI_CLASS} AS label,count(*) AS candidates,
        count(*) FILTER (WHERE review_status='Pending') AS pending,
        count(*) FILTER (WHERE review_status='Uncertain') AS uncertain,
        count(*) FILTER (WHERE review_status='Rejected') AS rejected,count(DISTINCT ({group})) AS groups
        FROM single_review_patches WHERE ({current}) AND {scope} GROUP BY 1""",(*args,*scope_args))}
    verified = {row["label"]:(row["verified"],row["verified_groups"]) for row in db.execute(f"""SELECT remapped_landcover_label AS label,
        count(*) AS verified,count(DISTINCT ({group})) AS verified_groups FROM single_review_patches
        WHERE review_status='Accepted' AND {scope} GROUP BY 1""",scope_args)}
    classes = []
    for label in TRAINING_CLASSES:
        count,groups = verified.get(label,(0,0))
        target = targets.overrides.get(label,targets.default)
        classes.append({"label":label,**{k:predicted.get(label,{}).get(k,0) for k in ("candidates","pending","uncertain","rejected","groups")},
                        "verified":count,"verified_groups":groups,"target":target,"remaining":max(0,target-count)})
    missing,stale = db.execute(f"""SELECT count(*) FILTER (WHERE ai IS NULL),
        count(*) FILTER (WHERE ai IS NOT NULL AND NOT coalesce(({current}),0))
        FROM single_review_patches WHERE {scope}""",(*args,*scope_args)).fetchone()
    result = {"classes":classes,"targets":targets.model_dump(),"missing":missing,"stale":stale,
              "model_version":version,"groups":[row[0] for row in db.execute(f"""SELECT DISTINCT ({group}) FROM single_review_patches
                     WHERE ({group}) IS NOT NULL AND {scope} ORDER BY 1""",scope_args)]}
    with _statistics_lock:
        if len(_statistics_cache)>=12:
            _statistics_cache.clear()
        _statistics_cache[key] = (now+4,result)
    return result
