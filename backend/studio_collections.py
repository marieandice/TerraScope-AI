"""Collection job locations, totals, and filterable history."""

import json
from .studio_scope import job_scope


ACTIVE = "('running','paused')"
FAILED = "('failed','completed_with_errors')"


def collection_location(settings):
    areas = settings.get("areas", [])
    names, points = [], []
    for area in areas:
        name = (area.get("region") or "").strip()
        if name and name not in names:
            names.append(name)
        coordinates = area.get("geometry", {}).get("coordinates", [])
        while coordinates and isinstance(coordinates[0], list):
            coordinates = coordinates[0]
        if len(coordinates) >= 2:
            longitude, latitude = coordinates[:2]
            points.append({"latitude": latitude, "longitude": longitude, "type": area["geometry"].get("type")})
    sites = names or [f"{point['latitude']:.4f}, {point['longitude']:.4f}" for point in points[:3]]
    return {"sites": sites[:3], "area_count": len(areas), "coordinates": points}


def collection_totals(db, active_jobs, owner=None):
    scope, args = job_scope(owner)
    jobs = dict(db.execute(f"""SELECT count(*) AS total,
        count(*) FILTER (WHERE status='completed') AS completed,
        count(*) FILTER (WHERE status IN {FAILED}) AS failed,
        count(*) FILTER (WHERE status='cancelled') AS cancelled,
        coalesce(max(updated) FILTER (WHERE status NOT IN {ACTIVE}),'') AS latest_terminal
        FROM jobs WHERE kind='collection' AND {scope}""", args).fetchone())
    jobs["queued"] = sum(job["collection_status"] == "queued" for job in active_jobs)
    jobs["active"] = len(active_jobs)
    patches = dict(db.execute(f"""SELECT coalesce(sum(items.downloaded),0) AS downloaded,
        count(*) FILTER (WHERE state='accepted') AS accepted,
        count(*) FILTER (WHERE state='rejected') AS rejected,
        count(*) FILTER (WHERE state='duplicate') AS duplicates
        FROM jobs JOIN items ON items.job=jobs.id WHERE jobs.kind='collection' AND {scope}""", args).fetchone())
    archive = db.execute(f"""SELECT count(*),coalesce(max(archived_at),'') FROM collection_job_archive
        JOIN jobs ON collection_job_archive.job=jobs.id WHERE {scope}""", args).fetchone()
    revision = [jobs["completed"], jobs["failed"], jobs["cancelled"], jobs.pop("latest_terminal"), *archive]
    return {**jobs, **patches}, revision


def history_query(filters, owner=None):
    conditions = ["j.kind='collection'", f"a.job IS {'NOT ' if filters.archived else ''}NULL"]
    scope, values = job_scope(owner,"j")
    conditions.append(scope)
    status_sql = {
        "all": f"j.status NOT IN {ACTIVE}", "active": f"j.status IN {ACTIVE}",
        "completed": "j.status='completed'", "failed": f"j.status IN {FAILED}", "cancelled": "j.status='cancelled'",
    }
    conditions.append(status_sql[filters.status])
    if filters.search.strip():
        conditions.append("""(instr(lower(j.id),?) OR instr(lower(j.name),?)
            OR EXISTS (SELECT 1 FROM json_each(j.settings,'$.areas') area
                WHERE instr(lower(json_extract(area.value,'$.region')),?)
                   OR instr(json_extract(area.value,'$.geometry.coordinates'),?)))""")
        values.extend([filters.search.strip().lower()] * 4)
    if filters.group.strip():
        conditions.append("""EXISTS (SELECT 1 FROM json_each(j.settings,'$.areas') area
            WHERE instr(lower(json_extract(area.value,'$.region')),?))""")
        values.append(filters.group.strip().lower())
    if filters.batch.strip():
        conditions.append("(instr(lower(j.name),?) OR instr(lower(j.id),?))")
        values.extend([filters.batch.strip().lower()] * 2)
    if filters.target:
        conditions.append("""(json_extract(j.settings,'$.candidate_label')=?
            OR EXISTS (SELECT 1 FROM json_each(j.settings,'$.areas') area WHERE json_extract(area.value,'$.candidate_label')=?))""")
        values.extend([filters.target] * 2)
    if filters.start:
        conditions.append("j.started>=?")
        values.append(filters.start.isoformat())
    if filters.end:
        conditions.append("substr(j.started,1,10)<=?")
        values.append(filters.end.isoformat())
    source = f"FROM jobs j LEFT JOIN collection_job_archive a ON a.job=j.id WHERE {' AND '.join(conditions)}"
    order = {
        "newest": "j.started DESC,j.id DESC", "oldest": "j.started,j.id",
        "accepted": "accepted DESC,j.started DESC,j.id DESC", "duration": "duration DESC,j.started DESC,j.id DESC",
    }[filters.sort]
    rows = f"""SELECT j.*,a.archived_at,
        (SELECT count(*) FROM items WHERE job=j.id AND state='accepted') AS accepted,
        round((julianday(j.updated)-julianday(j.started))*86400) AS duration
        {source} ORDER BY {order}"""
    return source, rows, values


def history_row(row):
    location = collection_location(json.loads(row["settings"]))
    return {key: row[key] for key in ("id", "name", "status", "started", "updated", "accepted", "archived_at")} | {
        "sites": location["sites"], "area_count": location["area_count"],
        "elapsed_seconds": max(0, int(row["duration"] or 0)),
    }


def collection_job(row, job):
    location = collection_location(json.loads(row["settings"]))
    counts = job["counts"]
    queued = row["status"] == "running" and not counts["working"] and job["progress"] == 0
    return {**job, **location, "collection_status": "queued" if queued else row["status"]}
