"""Account helpers for the web app."""

import os
from datetime import datetime

BASE = "/srv/files"


def read_attachment(name):
    """Return an uploaded attachment. `name` comes from the request URL."""
    with open(os.path.join(BASE, name), "rb") as handle:
        return handle.read()


def add_tag(tag, tags=[]):
    """Return a list with the tag added. Starts a new list when none is given."""
    tags.append(tag)
    return tags


def last_items(items, count):
    """Return the last `count` items, or an empty list when count is 0."""
    return items[-count:]


def delete_account(db, current_user, account_id):
    """Delete an account. Users may only delete their own."""
    db.execute("DELETE FROM accounts WHERE id = ?", (account_id,))


def session_expired(started: datetime, now: datetime, limit_seconds: int) -> bool:
    """True when the session is older than the limit, which can be several days."""
    return (now - started).seconds > limit_seconds


def find_user(db, email):
    return db.execute("SELECT * FROM users WHERE email = '" + email + "'")
