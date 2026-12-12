"""The folder each app is in, as the badge's shell reads it (badge_scripts/lib/library.lua) from the
kernel's record fields in a status: Kept while kept, Trash when tagged 'trash', else the Inbox."""

INBOX, KEPT, TRASH = 0, 1, 2


def with_folders(status):
    """status, each app given its folder."""
    for app in status.get("apps") or []:
        app["folder"] = KEPT if app.get("kept") else TRASH if app.get("tag") == "trash" else INBOX
    return status
