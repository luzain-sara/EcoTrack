"""Hourly submission limits that still hold when several requests arrive at the same moment.

A plain "count, and if under the limit insert" lets two simultaneous requests both see 9 of 10 and both insert. The routers keep that count as a
cheap early refusal (it runs before any file is uploaded) and ADD a second check AFTER the row is stored:

    insert the row  ->  count the citizen's rows of the last hour, this one included  ->  more than the limit?  delete this row and answer 429.

Why this cannot let the limit be exceeded: each request's insert is committed before its own count starts. Of any two overlapping requests one of
them therefore sees the other, so among the rows that survive the one that was stored last saw them all and would have withdrawn itself had they
been more than the limit. The price is that two requests racing at the very edge can both withdraw (the citizen is refused although one would have
fitted) and may leave a gap in the tracking numbers; both are harmless. No schema change is needed.

Failing safe: if the count or the delete itself fails, the stored submission is KEPT (a report that exists is never answered with a refusal);
the limit may then be exceeded by that one report, which is logged.
"""
import logging

from app.services.complaints import one_hour_ago

log = logging.getLogger(__name__)


def exceeded_after_insert(db, table: str, owner_column: str, owner_id: str, limit: int) -> bool:
    """True when, counting the row that was just stored, the owner has MORE than `limit` rows in the last hour."""
    try:
        result = (db.table(table).select("id", count="exact").eq(owner_column, owner_id)
                  .gte("created_at", one_hour_ago()).limit(1).execute())
        return (result.count or 0) > limit
    except Exception:
        log.exception("could not re-check the hourly limit for %s after storing a row; the row is kept", table)
        return False


def withdraw(db, table: str, row_id: str) -> bool:
    """Delete the row that was just stored (nothing refers to it yet: history, images and notifications are written afterwards)."""
    try:
        db.table(table).delete().eq("id", row_id).execute()
        return True
    except Exception:
        log.exception("could not withdraw %s %s after the hourly limit was exceeded; it is kept", table, row_id)
        return False
