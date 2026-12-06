"""Server-side visibility rules for private collection jobs and staged patches."""

from fastapi import HTTPException


def researcher(request):
    user = request.state.staff
    return user["id"] if user["role"] == "reviewer" else None


def job_scope(owner, alias="jobs"):
    if owner is None:
        return "1", []
    return f"json_extract({alias}.settings,'$.requested_by')=?", [owner]


def patch_scope(owner, *, alias="p", own_only=False, editable=False, official=False):
    stage = f"SELECT 1 FROM research_contributions c WHERE c.patch_id={alias}.patch_id"
    if official:
        return f"NOT EXISTS({stage})", []
    if owner is None:
        return "1", []
    owned = f"EXISTS({stage} AND c.owner_id=?"
    if editable:
        owned += " AND c.status IN ('staged','rejected','further_review')"
    owned += ")"
    if own_only:
        return owned, [owner]
    holdout = f"""EXISTS(SELECT 1 FROM studio_settings WHERE key='frozen_review_index_v1')
        AND NOT EXISTS(SELECT 1 FROM single_label_test_patches t WHERE t.patch_id={alias}.patch_id)
        AND NOT EXISTS(SELECT 1 FROM frozen_release_patches f WHERE f.pixel_sha256={alias}.pixel_sha256
            {" " if editable else "AND f.split='test'"})"""
    return f"({owned} OR (NOT EXISTS({stage}) AND {holdout}))", [owner]


def require_job(db, identifier, owner):
    clause, args = job_scope(owner)
    row = db.execute(f"SELECT * FROM jobs WHERE id=? AND {clause}", (identifier,*args)).fetchone()
    if row is None:
        raise HTTPException(404, "Dataset job not found.")
    return row


def visible_patch(db, identifier, owner):
    clause, args = patch_scope(owner)
    return db.execute(f"SELECT p.* FROM single_review_patches p WHERE p.patch_id=? AND {clause}",
                      (identifier,*args)).fetchone()
