"""Delete old files the user sent and files WhatsClaw made for them, so they do not pile up forever."""
import os
import time

FOLDERS = ("inbox", "outbox")


def purge(workspaces, days, now=time.time):
    """Remove files older than `days` from every session's inbox/outbox and from the staging folder.

    `days` <= 0 keeps everything. Returns how many files were removed. Never raises on a file it cannot
    delete (it may be open, or already gone).
    """
    if not days or days <= 0 or not os.path.isdir(workspaces):
        return 0
    cutoff = now() - days * 86400
    removed = 0
    roots = [os.path.join(workspaces, "_incoming")]
    try:
        names = os.listdir(workspaces)
    except OSError:
        return 0
    for name in names:
        if name.startswith("_"):
            continue
        roots += [os.path.join(workspaces, name, f) for f in FOLDERS]
    for root in roots:
        for folder, _, files in os.walk(root):
            for f in files:
                path = os.path.join(folder, f)
                try:
                    if not os.path.islink(path) and os.path.getmtime(path) < cutoff:
                        os.remove(path)
                        removed += 1
                except OSError:
                    continue
    return removed
