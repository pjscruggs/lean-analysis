"""Print import, line width and name examples from the verified local archives."""

import re
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from matching import SourceFile, numbers, read_catalog, rows
from verify import Block

IMPORT_CALLER = 136872
"""GRH file ID used to display mapped imports in their original order."""

NAME_LINES = ((136500, 113), (189489, 113), (213114, 114), (226393, 113))
"""File IDs and one-based line numbers for the same declaration in N, E, S and D."""


def source_line(raw: BinaryIO, file: SourceFile, line: int) -> str:
    """Read one numbered line from a catalog entry in release.bin, without the line ending."""
    raw.seek(file.offset)
    return raw.read(file.size).decode("utf8").splitlines()[line - 1]


def show_imports(files: dict[int, SourceFile], out: Path, mapping: dict[int, int]) -> None:
    """Print a GRH caller and each internal import alongside its matched S module."""
    print("\nImport example. Internal targets in their published sequence")
    print(files[IMPORT_CALLER].module, "->", files[mapping[IMPORT_CALLER]].module)
    for caller, line, target in numbers(out / "edges.tsv"):
        if caller == IMPORT_CALLER:
            print(line, files[target].module, "->", files[mapping[target]].module)


def show_width(raw: BinaryIO, files: dict[int, SourceFile], out: Path) -> None:
    """Print and verify the longest GRH line in four-way blocks with equal N and S gaps.

    Select the first maximum in table order. Apply the line offset to each
    source's starting line and check both widths against the original text.
    """
    print("\nWidth example. Longest original line in a four-way block with identical gaps")
    blocks = {
        block.number: block
        for block in map(Block._make, numbers(out / "blocks.tsv"))
        if block.quartet >= 0 and block.same_gaps
    }
    number, offset, before, after = max(
        (row for row in numbers(out / "widths.tsv") if row[0] in blocks), key=lambda row: row[2]
    )
    block = blocks[number]
    for i, start, width in [(block.n, block.n_line, before), (block.s, block.s_line, after)]:
        line = start + offset
        print(files[i].member, "line", line, "width", width)
        text = source_line(raw, files[i], line)
        if len(text) != width:
            raise ValueError("Example width differs from the underlying source")
        print(text)


def occurrences(raw: BinaryIO, tmp: Path, name: str) -> Iterator[tuple[int, int, str]]:
    """Yield the file ID, line number and text for each whole-name match in GRH.

    Scan the initial N segment of release.bin in index order. Multiple matches
    on one line produce separate records.
    """
    pattern = re.compile(r"(?<![\w'!?])" + re.escape(name) + r"(?![\w'!?])")
    needle = name.encode("utf8")
    raw.seek(0)
    for i, release, size, _ in rows(tmp / "scan.tsv"):
        if release != "N":
            break
        data = raw.read(int(size))
        if needle not in data:
            continue
        for n, line in enumerate(data.decode("utf8").splitlines(), 1):
            for _ in pattern.finditer(line):
                yield int(i), n, line


def show_names(raw: BinaryIO, files: dict[int, SourceFile], tmp: Path) -> None:
    """Print aligned declaration lines and every occurrence of the selected GRH name."""
    print("\nName reuse. Corresponding lines in N, E, S and D")
    for i, line in NAME_LINES:
        print(files[i].member, "line", line)
        print(source_line(raw, files[i], line))
    caller, line = NAME_LINES[0]
    name = source_line(raw, files[caller], line).split()[1]
    print("\nEvery GRH occurrence of", name)
    for i, n, text in occurrences(raw, tmp, name):
        print(f"File {i}, line {n}", text)


def show(tmp: Path, local: Path, out: Path, maps: dict[str, dict[int, int]]) -> None:
    """Display the examples using one run's scratch bytes, catalog, tables and matches."""
    files = read_catalog(local)
    show_imports(files, out, maps["NS"])
    with (tmp / "release.bin").open("rb") as raw:
        show_width(raw, files, out)
        show_names(raw, files, tmp)
