"""Assemble release archives in manifest order and verify their sizes and SHA-256 hashes."""

import hashlib
import json
import os
import tempfile
import time
import urllib.request
from http.client import HTTPException
from pathlib import Path
from typing import BinaryIO

ROOT = Path(__file__).resolve().parent
"""Repository root used for resolving the manifest and reference data."""

INPUTS = json.loads((ROOT / "inputs.json").read_text(encoding="utf-8"))
"""Ordered archive descriptions, including the URLs of any consecutive parts."""

CHUNK = 1024 * 1024
"""Maximum number of bytes per read when hashing or copying an archive."""


def digest(path: Path) -> str:
    """Stream a file as raw bytes and return its lowercase SHA-256 hex digest."""
    sha = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(CHUNK):
            sha.update(block)
    return sha.hexdigest()


def check(file: Path, item: dict) -> None:
    """Raise ValueError if the file size or digest differs from its manifest entry."""
    if file.stat().st_size != item["bytes"] or digest(file) != item["sha256"]:
        raise ValueError(
            f"Wrong length or SHA-256 for {file}. Expected {item['bytes']} bytes "
            f"and {item['sha256']}. Move the file aside and try again."
        )


def append_url(out: BinaryIO, url: str, limit: int) -> None:
    """Append one part to a seekable output file, retrying interrupted transfers.

    Each retry starts at the original file position, preserving earlier parts.
    The size limit applies to the entire assembled archive, in bytes.
    """
    start = out.tell()
    for attempt in range(3):
        out.seek(start)
        out.truncate()
        print(f"  Fetching {url}", flush=True)
        req = urllib.request.Request(
            url, headers={"User-Agent": "LeanProvenance/1.0 (replication study)"}
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as incoming:
                while block := incoming.read(CHUNK):
                    if out.tell() + len(block) > limit:
                        raise ValueError(f"Too many bytes returned by {url}")
                    out.write(block)
                length = incoming.headers.get("Content-Length")
                if out.tell() == start or (length and out.tell() - start != int(length)):
                    raise OSError("Incomplete response")
            return
        except (OSError, HTTPException) as error:
            if attempt == 2:
                raise OSError(
                    f"Cannot retrieve {url} ({error}). See README.md for offline use."
                ) from error
            time.sleep(2**attempt)


def download(file: Path, item: dict) -> None:
    """Join a manifest entry's parts and atomically install the verified archive.

    The temporary file shares the destination directory and is removed on failure.
    """
    tmp = tempfile.NamedTemporaryFile(dir=file.parent, delete=False, suffix=".partial")
    try:
        with tmp:
            for url in item["join_in_order"]:
                append_url(tmp, url, item["bytes"])
        check(Path(tmp.name), item)
        os.replace(tmp.name, file)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def prepare(directory: Path, offline: bool) -> None:
    """Verify the external archive cache and fetch missing files unless offline.

    A missing offline file raises FileNotFoundError. Invalid cached files raise
    ValueError and are left in place for inspection.
    """
    if directory.resolve().is_relative_to(ROOT):
        raise ValueError("Choose an input directory outside the distribution.")
    directory.mkdir(parents=True, exist_ok=True)
    for item in INPUTS:
        file = directory / item["file"]
        if file.resolve().parent != directory.resolve():
            raise ValueError(f"Unexpected archive path {file}")
        if file.exists():
            check(file, item)
        elif offline:
            raise FileNotFoundError(f"Missing {file}. Run without --offline to download it.")
        else:
            download(file, item)
        print(f"SHA-256 OK  {file.name}", flush=True)
