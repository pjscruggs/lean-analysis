"""Index Lean files in archive order and record the byte ranges used by the scanner."""

import csv
import hashlib
import tarfile
from collections.abc import Iterator
from pathlib import Path

from archives import INPUTS

PREFIX = {
    "N": "Development.ResolutionOfSingularities.EmbeddedResolution.",
    "E": "Desingularization.LogResolution.ResolutionOverIntegers.HironakaResolution.",
    "S": "ResolutionCharZero.",
    "D": "R.",
}
"""Dotted module prefix of each comparison tree, including its trailing separator."""


def lean_files(archive: Path) -> Iterator[tuple[str, bytes]]:
    """Yield regular Lean members as (archive path, raw bytes) in stored order.

    Stream the compressed tar file without extracting its directory structure.
    Periodically discard cached member metadata to limit memory on large archives.
    """
    count = 0
    with tarfile.open(archive, "r|gz", bufsize=1 << 14, encoding="utf-8") as tar:
        for member in tar:
            if not member.isfile() or not member.name.endswith(".lean"):
                continue
            with tar.extractfile(member) as source:
                yield member.name, source.read()
            count += 1
            if count % 10000 == 0:
                tar.members.clear()


def module_location(release: str, member: str) -> tuple[str, str, str] | None:
    """Return the tree label, project and dotted module for a Lean archive path.

    Each release has a different number of leading path components. Files outside
    the four comparison trees return None and still participate in the scan.
    """
    parts = member.removesuffix(".lean").split("/")
    project = parts[1] if release == "D" else release
    depth = {"N": 2, "A": 1, "D": 3}[release]
    module = ".".join(parts[depth:])
    for view in "ES" if release == "A" else release:
        if module.startswith(PREFIX[view]):
            return view, project, module
    return None


def capture(inputs: Path, tmp: Path, local: Path) -> int:
    """Write the scanner inputs and source catalog, returning the total Lean file count.

    Assign consecutive IDs across all archives in inputs. The scratch directory
    tmp receives the concatenated bytes and scan index. The local catalog records
    offsets for files in the comparison trees. Validate file and line totals for
    each archive, counting a final unterminated line.
    """
    index = 0
    with (
        (tmp / "release.bin").open("wb", buffering=1 << 22) as payload,
        (tmp / "scan.tsv").open("w", encoding="utf8", newline="") as meta,
        (local / "files.tsv").open("w", encoding="utf8", newline="") as files,
    ):
        scanner = csv.writer(meta, delimiter="\t", lineterminator="\n")
        catalog = csv.writer(files, delimiter="\t", lineterminator="\n")
        scanner.writerow("id release bytes sha256".split())
        catalog.writerow("id view project archive member module offset bytes sha256".split())
        for item in INPUTS:
            name, group = item["file"], item["release"]
            print(f"Reading {name}", flush=True)
            count = lines = 0
            for member, data in lean_files(inputs / name):
                sha = hashlib.sha256(data).hexdigest()
                scanner.writerow([index, group, len(data), sha])
                location = module_location(group, member)
                if location:
                    view, project, module = location
                    catalog.writerow(
                        [index, view, project, name, member, module, payload.tell(), len(data), sha]
                    )
                payload.write(data)
                index += 1
                lines += data.count(b"\n") + int(bool(data) and not data.endswith(b"\n"))
                count += 1
            if (count, lines) != (item["lean_files"], item["lines"]):
                raise ValueError(f"Unexpected file or line count in {name}: {count}, {lines}")
    print(f"Read {index:,} Lean files", flush=True)
    return index
