"""Deliver contribution notifications across the Studio and staff databases."""

import json
import logging
import sqlite3
from uuid import uuid4

from .studio_store import encode, now

logger = logging.getLogger(__name__)


def enqueue(db, action, actor, count, *, recipients=None, decision=None, note=""):
    event = {"kind": action, "actor": {key: actor[key] for key in ("id", "username")},
             "actor_name": actor["full_name"], "count": count, "recipients": recipients,
             "decision": decision, "note": note}
    db.execute("INSERT INTO contribution_outbox VALUES(?,?,?)", (uuid4().hex, now(), encode(event)))


def deliver_pending(studio, staff):
    with studio.connect() as db:
        rows = db.execute("SELECT id,payload FROM contribution_outbox ORDER BY created_at,id LIMIT 20").fetchall()
    for row in rows:
        event = json.loads(row["payload"])
        with staff.connect(write=True) as db:
            fresh = db.execute("INSERT OR IGNORE INTO delivered_contribution_events VALUES(?)", (row["id"],)).rowcount
            if fresh and event["kind"] == "contribution_submitted":
                staff.log(event["kind"], event["actor"], details=str(event["count"]), db=db)
                for recipient in db.execute("SELECT id FROM users WHERE role='administrator' AND is_active=1"):
                    staff.notify(db, recipient["id"], "research_submission", "Research contributions awaiting approval",
                                 f"{event['actor_name']} submitted {event['count']} verified patches.")
            elif fresh:
                decision = event["decision"].replace("_", " ")
                staff.log(event["kind"], event["actor"], details=f"{event['count']} {decision}", db=db)
                for recipient, count in event["recipients"].items():
                    if db.execute("SELECT 1 FROM users WHERE id=?", (recipient,)).fetchone():
                        staff.notify(db, recipient, "research_decision", f"Research contributions · {decision}",
                                     f"An administrator reviewed {count} of your submitted patches. {event['note']}".rstrip())
        with studio.connect(write=True) as db:
            db.execute("DELETE FROM contribution_outbox WHERE id=?", (row["id"],))


def attempt_delivery(studio, staff):
    try:
        deliver_pending(studio, staff)
    except sqlite3.Error:
        logger.exception("Contribution notifications are queued for retry.")
