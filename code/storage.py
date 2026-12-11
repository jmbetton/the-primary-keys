"""Read and write report files in a local folder or a Google Cloud Storage bucket.

REPORTS_LOCATION in .env picks where:
- a folder, e.g. "data/raw/reports" (relative to the repo root) or an absolute path
- a bucket, e.g. "gs://my-bucket/reports"

Every other script goes through the four functions below, so switching between the
two is only a change to REPORTS_LOCATION:

    list_files()                         -> sorted list of file names
    read_file(name)                      -> bytes
    write_file(name, data, metadata)     -> saves the file and its metadata
    get_metadata(name)                   -> dict, or None if the file isn't stored

get_metadata() returns the custom metadata given to write_file() (all values are
strings) plus three entries filled in by storage: "size" (bytes), "md5" (hex) and
"content_type".

In a bucket, metadata is stored on the object itself. In a folder, it goes in a
JSON file per report under a "_metadata" subfolder.
"""

import base64
import hashlib
import json
import mimetypes
import os
from functools import cache
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / ".env")

METADATA_FOLDER = "_metadata"

# mimetypes doesn't know every extension the reports use.
CONTENT_TYPES = {".pdf": "application/pdf", ".htm": "text/html", ".html": "text/html"}


def content_type_for(name):
    """Return a file's content type, guessed from its extension."""
    suffix = Path(name).suffix.lower()
    return (
        CONTENT_TYPES.get(suffix)
        or mimetypes.guess_type(name)[0]
        or "application/octet-stream"
    )


def check_name(name):
    """Return name if it is a plain file name; raise ValueError otherwise."""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        raise ValueError(f"Not a plain file name: {name!r}")
    return name


class LocalStorage:
    """Files in a folder; metadata in <folder>/_metadata/<name>.json."""

    def __init__(self, folder):
        """Store files in folder (a relative path is under the repo root)."""
        self.folder = Path(folder)
        if not self.folder.is_absolute():
            self.folder = REPO_ROOT / self.folder
        self.metadata_folder = self.folder / METADATA_FOLDER

    def list_files(self):
        """Return the sorted names of the files in the folder."""
        if not self.folder.exists():
            return []
        return sorted(
            path.name
            for path in self.folder.iterdir()
            if path.is_file() and not path.name.startswith(".")  # skip .tmp leftovers
        )

    def read_file(self, name):
        """Return the file's bytes."""
        return (self.folder / check_name(name)).read_bytes()

    def write_file(self, name, data, metadata):
        """Save the file and its metadata JSON (with size, MD5 and content type)."""
        check_name(name)
        self.metadata_folder.mkdir(parents=True, exist_ok=True)
        record = dict(metadata)
        record["size"] = str(len(data))
        record["md5"] = hashlib.md5(data).hexdigest()
        record["content_type"] = content_type_for(name)
        # Write to a temporary name, then rename, so an interrupted run never leaves
        # a half-written file. The metadata is written last: a file without
        # metadata counts as not stored and is fetched again.
        self._replace(self.folder / name, data)
        self._replace(
            self.metadata_folder / f"{name}.json",
            json.dumps(record, indent=2, sort_keys=True).encode(),
        )

    def get_metadata(self, name):
        """Return the file's metadata dict, or None if the file is not stored."""
        path = self.metadata_folder / f"{check_name(name)}.json"
        if not path.exists() or not (self.folder / name).exists():
            return None
        return json.loads(path.read_text())

    @staticmethod
    def _replace(path, data):
        """Write data to path through a temporary file, so it is never half-written."""
        temporary = path.with_name(f".{path.name}.tmp")
        temporary.write_bytes(data)
        temporary.replace(path)


class BucketStorage:
    """Objects under gs://<bucket>/<prefix>/; metadata on each object."""

    def __init__(self, uri):
        """Connect to the bucket and prefix given by a gs://bucket/prefix URI."""
        from google.cloud import storage  # only needed when a bucket is used

        bucket_name, _, prefix = uri.removeprefix("gs://").partition("/")
        self.prefix = f"{prefix.strip('/')}/" if prefix.strip("/") else ""
        client = storage.Client(project=os.getenv("GCP_PROJECT_ID") or None)
        self.bucket = client.bucket(bucket_name)

    def list_files(self):
        """Return the sorted names of the files under the prefix."""
        names = (
            blob.name.removeprefix(self.prefix)
            for blob in self.bucket.list_blobs(prefix=self.prefix)
        )
        return sorted(name for name in names if name and "/" not in name)

    def read_file(self, name):
        """Return the file's bytes."""
        return self.bucket.blob(self.prefix + check_name(name)).download_as_bytes()

    def write_file(self, name, data, metadata):
        """Upload the file with its metadata attached."""
        blob = self.bucket.blob(self.prefix + check_name(name))
        blob.metadata = {key: str(value) for key, value in metadata.items()}
        blob.upload_from_string(data, content_type=content_type_for(name))

    def get_metadata(self, name):
        """Return the file's metadata plus size, MD5 and content type, or None if
        the file is not stored."""
        blob = self.bucket.get_blob(self.prefix + check_name(name))
        if blob is None:
            return None
        record = dict(blob.metadata or {})
        record["size"] = str(blob.size)
        # GCS gives the MD5 in base64; convert to hex to match the local folder.
        record["md5"] = base64.b64decode(blob.md5_hash).hex() if blob.md5_hash else None
        record["content_type"] = blob.content_type
        return record


@cache
def get_storage():
    """Return the storage chosen by REPORTS_LOCATION (created once per run)."""
    location = os.getenv("REPORTS_LOCATION")
    if not location:
        raise RuntimeError(
            "Set REPORTS_LOCATION in .env (a folder or gs://bucket/path)"
        )
    if location.startswith("gs://"):
        return BucketStorage(location)
    return LocalStorage(location)


def list_files():
    """Return the sorted names of the stored files."""
    return get_storage().list_files()


def read_file(name):
    """Return a stored file's bytes."""
    return get_storage().read_file(name)


def write_file(name, data, metadata):
    """Save a file's bytes and its metadata dict to storage."""
    get_storage().write_file(name, data, metadata)


def get_metadata(name):
    """Return a stored file's metadata dict, or None if it is not stored."""
    return get_storage().get_metadata(name)
