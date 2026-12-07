"""Stable content identity for upload de-duplication.

Paths remain the human-facing ledger keys for backward compatibility.  The
content index prevents the same bytes from being published again when a video
is copied into another folder or upload group.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from pathlib import Path


class AtomicJsonFile:
    """Small JSON index with an all-or-nothing replacement."""

    def __init__(self, path):
        self.path = Path(path)

    def load(self):
        if not self.path.exists():
            return {"version": 1, "fingerprints": {}}
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"version": 1, "fingerprints": {}}
        if not isinstance(value, dict) or not isinstance(value.get("fingerprints"), dict):
            return {"version": 1, "fingerprints": {}}
        return value

    def save(self, value):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("w", encoding="utf-8") as handle:
                json.dump(value, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)


class ContentIdentity:
    """Cache path metadata and compute SHA-256 only when a file may be new."""

    def __init__(self, cache_path):
        self.cache = AtomicJsonFile(cache_path)
        self.data = self.cache.load()
        self.dirty = False

    @staticmethod
    def _stat(path):
        info = Path(path).stat()
        return {"size": int(info.st_size), "mtime_ns": int(info.st_mtime_ns)}

    def digest(self, path):
        path = Path(path).resolve()
        stat = self._stat(path)
        key = os.path.normcase(str(path))
        fingerprints = self.data["fingerprints"]
        saved = fingerprints.get(key)
        if (saved and saved.get("size") == stat["size"]
                and saved.get("mtime_ns") == stat["mtime_ns"]
                and saved.get("sha256")):
            return saved["sha256"]
        hasher = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                hasher.update(chunk)
        value = hasher.hexdigest()
        fingerprints[key] = {**stat, "sha256": value}
        self.dirty = True
        return value

    def known(self, path):
        """Return a cached digest without hashing; useful during a directory scan."""
        path = Path(path).resolve()
        key = os.path.normcase(str(path))
        saved = self.data["fingerprints"].get(key)
        if not saved or not saved.get("sha256"):
            return None
        try:
            stat = self._stat(path)
        except OSError:
            return None
        if saved.get("size") != stat["size"] or saved.get("mtime_ns") != stat["mtime_ns"]:
            return None
        return saved["sha256"]

    def flush(self):
        if self.dirty:
            self.cache.save(self.data)
            self.dirty = False
