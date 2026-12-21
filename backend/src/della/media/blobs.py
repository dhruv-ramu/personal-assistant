"""Private blob storage on a local volume. Never served statically.

Keys are generated (`<owner>/<sha[:2]>/<artifact-uuid>`), never derived from client filenames, and
every resolved path is checked to stay inside the root. Files are written 0600 via a temp file and
an atomic rename. A production object-store adapter can implement the same three functions."""

from __future__ import annotations

import os
import uuid
from pathlib import Path


class BlobStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.tmp = self.root / ".incoming"

    def ensure(self) -> None:
        self.tmp.mkdir(parents=True, exist_ok=True, mode=0o700)

    def new_temp_path(self) -> Path:
        self.ensure()
        return self.tmp / f"{uuid.uuid4().hex}.part"

    @staticmethod
    def make_key(owner_id: uuid.UUID, sha256: str, artifact_id: uuid.UUID) -> str:
        return f"{owner_id}/{sha256[:2]}/{artifact_id}"

    def path_for(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if not p.is_relative_to(self.root) or p == self.root or ".incoming" in p.parts:
            raise ValueError("storage key escapes blob root")
        return p

    def commit(self, temp: Path, key: str) -> Path:
        dest = self.path_for(key)
        dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(temp, 0o600)
        os.replace(temp, dest)
        return dest

    def read(self, key: str) -> bytes:
        return self.path_for(key).read_bytes()

    def delete(self, key: str) -> None:
        self.path_for(key).unlink(missing_ok=True)
