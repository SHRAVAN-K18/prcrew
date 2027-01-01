## Automated review: Changes needed

**Findings:** 3 critical, 1 high, 2 medium | **Generated tests:** failed

This adds accounts.py, a module of six web app helpers covering attachments, tags, list slicing, account deletion, session expiry and user lookup. Start with the three security holes: the unchecked file path in `read_attachment`, the missing ownership check in `delete_account`, and the SQL built from the email in `find_user`. Then fix `session_expired`, which ignores whole days and so can treat old sessions as valid.

### Critical: Path traversal in read_attachment
`accounts.py:11`

`name` comes from the request URL and is joined to BASE unchecked. A name such as `../../etc/passwd`, or an absolute path such as `/etc/passwd` (which makes os.path.join discard BASE), returns any file the process can read.

**Fix:** Resolve the path with os.path.realpath and reject it unless os.path.commonpath([realpath(BASE), path]) equals realpath(BASE).

### Critical: delete_account does not check ownership
`accounts.py:28`

The docstring says users may only delete their own account, but `current_user` is never used. Any caller who passes another user's account_id deletes that account.

**Fix:** Compare account_id with the current user's account id before deleting and raise a permission error on mismatch, or add the owner to the WHERE clause.

### Critical: SQL built by joining strings
`accounts.py:37`

`return db.execute("SELECT * FROM users WHERE email = '" + email + "'")`

**Fix:** Pass the values as query parameters.

### High: Session expiry ignores whole days
`accounts.py:33`

`timedelta.seconds` holds only the part below one day (0 to 86399). A session 1 day and 5 seconds old counts as 5 seconds, so it passes as valid. With a limit of one day or more, which the docstring allows, sessions never expire.

**Fix:** Use `(now - started).total_seconds() > limit_seconds`.

### Medium: Do not use mutable data structures for parameter defaults
`accounts.py:15`

Ruff B006

**Fix:** Replace with `None`; initialize within function

### Medium: last_items returns everything when count is 0
`accounts.py:23`

With count = 0, `items[-0:]` is `items[0:]`, so the full list is returned instead of the empty list the docstring promises.

**Fix:** Return an empty list when count is 0, for example `return items[-count:] if count > 0 else []`.

### Affected modules

- **accounts.py: read_attachment** (high risk): Returns the bytes of a file under /srv/files, using a name taken from the request URL. The name is not checked, so '../' sequences or an absolute path can read any file the process can access.
- **accounts.py: delete_account** (high risk): Deletes an account by id. The docstring says users may only delete their own, but current_user is never used, so the function itself lets any caller delete any account.
- **accounts.py: find_user** (high risk): Looks up a user by email by joining the email into the SQL string. A crafted email can inject SQL. delete_account already uses a parameterized query, and this should too.
- **accounts.py: session_expired** (high risk): Checks session age against a limit using timedelta.seconds, which leaves out whole days. With a limit of one day or more it never returns True, and with shorter limits a session older than a day can appear valid again. total_seconds() would give the full age.
- **accounts.py: add_tag** (medium risk): Appends a tag and returns the list. The default list is shared between calls, so tags from one call without a list appear in later ones, possibly across users. The docstring promises a new list each time. A list passed in is also modified in place.
- **accounts.py: last_items** (medium risk): Returns the last count items. When count is 0 it returns the whole list, not the empty list the docstring promises.
