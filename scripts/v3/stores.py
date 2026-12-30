"""Where a release is read from and written to: a local directory or Hugging Face.

Both offer the same six calls, so a dry run follows the same code path as a
real sync up to the last step.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from common import STATE_PATH


class LocalStore:
    """A release on disk: <root>/dataset and <root>/bucket, as export.py writes them."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def head(self) -> str | None:
        return None

    def released(self) -> bool:
        return (self.root / "dataset" / "catalog.json").is_file()

    def fetch(self, path: str) -> Path:
        return self.root / "dataset" / path

    def fetch_state(self) -> Path | None:
        p = self.root / "bucket" / STATE_PATH
        return p if p.is_file() else None

    def commit(self, files: dict[str, Path], message: str, parent: str | None) -> str:
        self._copy(files, "dataset")
        return "local"

    def put_bucket(self, files: dict[str, Path]) -> None:
        self._copy(files, "bucket")

    def _copy(self, files: dict[str, Path], where: str) -> None:
        for rel, src in files.items():
            dest = self.root / where / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, dest)


class HfStore:
    """The public dataset and the private bucket. The token comes from HF_TOKEN only."""

    def __init__(self, dataset_id: str, bucket_id: str, cache: Path):
        from huggingface_hub import HfApi
        # token=False: never fall back to a login stored on the machine.
        self.api = HfApi(token=os.environ.get("HF_TOKEN") or False)
        self.dataset_id, self.bucket_id, self.cache = dataset_id, bucket_id, Path(cache)
        self._head: str | None = None

    def head(self) -> str:
        """The commit every read of this run is pinned to."""
        if self._head is None:
            self._head = self.api.dataset_info(self.dataset_id).sha
        return self._head

    def released(self) -> bool:
        return self.api.file_exists(self.dataset_id, "catalog.json", repo_type="dataset", revision=self.head())

    def fetch(self, path: str) -> Path:
        return Path(self.api.hf_hub_download(self.dataset_id, path, repo_type="dataset", revision=self.head(),
                                             local_dir=self.cache / "dataset"))

    def fetch_state(self) -> Path | None:
        if not self.api.token:                  # a dry run without a token cannot see the private bucket
            return None
        info = list(self.api.get_bucket_paths_info(self.bucket_id, [STATE_PATH]))
        if not info:
            return None
        dest = self.cache / "bucket" / STATE_PATH
        dest.parent.mkdir(parents=True, exist_ok=True)
        self.api.download_bucket_files(self.bucket_id, [(info[0], dest)], raise_on_missing_files=True)
        return dest

    def commit(self, files: dict[str, Path], message: str, parent: str | None) -> str:
        from huggingface_hub import CommitOperationAdd
        ops = [CommitOperationAdd(path_in_repo=rel, path_or_fileobj=str(src)) for rel, src in sorted(files.items())]
        # parent_commit: refused if anything else was committed since head().
        return self.api.create_commit(self.dataset_id, ops, commit_message=message, repo_type="dataset",
                                      parent_commit=parent).oid

    def put_bucket(self, files: dict[str, Path]) -> None:
        self.api.batch_bucket_files(self.bucket_id, add=[(str(src), rel) for rel, src in files.items()])
