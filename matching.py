"""Select mutual file matches by fingerprint overlap, then compare internal imports."""

import csv
from collections import Counter, defaultdict, deque
from collections.abc import Iterable, Iterator
from itertools import combinations
from pathlib import Path
from random import Random
from typing import NamedTuple

from capture import PREFIX

VIEWS = "NESD"
"""Tree labels in numeric ID order for module records and four-way matches."""

MIN_INTERNAL_IMPORTS = 2
"""Minimum number of internal targets required for the import order test."""


def write(path: Path, fields: str, data: Iterable[Iterable]) -> None:
    """Write UTF-8 TSV rows with LF endings and a header split from space-separated fields."""
    with path.open("w", encoding="utf8", newline="") as f:
        writer = csv.writer(f, delimiter="\t", lineterminator="\n")
        writer.writerow(fields.split())
        writer.writerows(data)


def rows(path: Path) -> Iterator[list[str]]:
    """Yield tab-separated fields as strings in file order, skipping the header."""
    with path.open(encoding="utf8", newline="") as f:
        reader = csv.reader(f, delimiter="\t")
        next(reader)
        yield from reader


def numbers(path: Path) -> Iterator[tuple[int, ...]]:
    """Yield the data rows of an integer-only TSV as tuples in column order."""
    for row in rows(path):
        yield tuple(map(int, row))


class SourceFile(NamedTuple):
    """Location and identity of one Lean source file in the local catalog."""

    view: str
    """Letter identifying the module's comparison tree."""
    project: str
    """Arithmetic project directory or release label for the other archives."""
    archive: str
    """Filename of the assembled archive."""
    member: str
    """Original path inside the archive."""
    module: str
    """Full dotted module name used by imports."""
    offset: int
    """Zero-based byte position of this file in release.bin."""
    size: int
    """Number of bytes to read at the recorded offset."""
    sha256: str
    """Hex digest of the uncompressed source bytes."""


def read_catalog(local: Path) -> dict[int, SourceFile]:
    """Index files.tsv by capture ID, preserving duplicate files and archive order."""
    catalog = rows(local / "files.tsv")
    return {
        int(i): SourceFile(view, project, archive, member, module, int(offset), int(size), sha)
        for i, view, project, archive, member, module, offset, size, sha in catalog
    }


class Module(NamedTuple):
    """Numeric attributes of a module used to select matches and compare imports."""

    view: int
    """Zero-based index of the comparison tree in VIEWS."""
    rank: int
    """Zero-based position of the full name in the tree's lexical ordering."""
    folder: int
    """ID shared by modules under the same parent in this tree."""
    band: int
    """Leaf name length divided by five, rounded down."""
    canonical: int
    """First file ID with identical bytes in this release."""
    rare: int
    """Number of distinct fingerprints retained after frequency filtering."""


def module_rows(records, scans):
    """Yield each module's ID and numeric attributes in tree and archive order.

    Compute name ranks within each tree. Assign folder IDs in order of first
    appearance so that repeated runs use the same groups for the shuffles.
    """
    folders = {}
    for view_id, view in enumerate(VIEWS):
        names = {i: r.module for i, r in records.items() if r.view == view}
        order = {i: k for k, i in enumerate(sorted(names, key=names.get))}
        for i, name in names.items():
            parent, _, leaf = name.removeprefix(PREFIX[view]).rpartition(".")
            folder = folders.setdefault((view, parent), len(folders))
            yield i, view_id, order[i], folder, len(leaf) // 5, *scans[i]


def candidate_rows(tmp: Path, records: dict[int, SourceFile]):
    """Yield file IDs and shared fingerprint counts for pairs in distinct trees."""
    for i, j, votes, _ in numbers(tmp / "pairs.tsv"):
        if i in records and j in records and records[i].view != records[j].view:
            yield i, j, votes


def edge_rows(tmp: Path, records: dict[int, SourceFile]):
    """Yield caller ID, source line and target ID for each internal import in order."""
    keys = {(r.view, r.module): i for i, r in records.items()}
    for caller, line, name in rows(tmp / "imports.tsv"):
        i = int(caller)
        if i in records:
            view = records[i].view
            if name.startswith(PREFIX[view]):
                yield i, int(line), keys[view, name]


def collect(tmp: Path, local: Path, out: Path) -> dict[int, str]:
    """Write module, candidate and edge tables and return the names keyed by file ID.

    Join scanner results in tmp to the local catalog. Keep only canonical D
    files and retain every S path for resolving import targets.
    """
    records = read_catalog(local)
    scans = {i: (c, rare) for i, c, _, rare in numbers(tmp / "fingerprints.tsv") if i in records}
    records = {i: r for i, r in records.items() if r.view != "D" or scans[i][0] == i}
    write(
        out / "modules.tsv",
        "id view rank folder length_band canonical rare",
        module_rows(records, scans),
    )
    write(out / "candidates.tsv", "left right shared", candidate_rows(tmp, records))
    write(out / "edges.tsv", "caller line target", edge_rows(tmp, records))
    return {i: r.module for i, r in records.items()}


def load_graph(out: Path) -> tuple[dict[int, Module], dict[int, list[int]]]:
    """Return module metadata and ordered internal targets keyed by caller ID.

    Modules without outgoing edges have an empty target list.
    """
    modules = {i: Module(*m) for i, *m in numbers(out / "modules.tsv")}
    deps = {i: [] for i in modules}
    for caller, line, target in numbers(out / "edges.tsv"):
        deps[caller].append(target)
    return modules, deps


def reciprocal(modules, candidates):
    """Yield unambiguous mutual best matches as (left ID, right ID, shared, Dice).

    Rank candidates separately for each partner tree, breaking equal Dice scores
    by shared fingerprint count. Discard remaining ties among mutual matches.
    """
    best = {}
    scores = []
    for i, j, shared in candidates:
        a, b = modules[i], modules[j]
        score = 2 * shared / (a.rare + b.rare)
        rank = (score, shared)
        left, right = (i, b.view), (j, a.view)
        for key in (left, right):
            best[key] = max(best.get(key, (-1, 0)), rank)
        scores.append((left, right, rank))
    mutual = [(x, y, r) for x, y, r in scores if best[x] == best[y] == r]
    multiplicity = Counter(key for x, y, _ in mutual for key in (x, y))
    for x, y, (score, shared) in mutual:
        if multiplicity[x] == multiplicity[y] == 1:
            yield x[0], y[0], shared, score


def pair_maps(modules, selected, minimum=4, cutoff=0.50):
    """Index selected matches in both directions by tree pair and source file ID.

    Require at least minimum shared fingerprints and a Dice score of at least
    cutoff. For example, maps["NS"][n] gives the S file paired with N file n.
    """
    maps = defaultdict(dict)
    for i, j, shared, score in selected:
        if shared >= minimum and score >= cutoff:
            a, b = VIEWS[modules[i].view], VIEWS[modules[j].view]
            maps[a + b][i] = j
            maps[b + a][j] = i
    return maps


def quartets(maps):
    """Yield IDs in N, E, S, D order where all six pairwise matches agree."""
    for n in maps["NS"]:
        ids = {"N": n, **{v: maps["N" + v].get(n) for v in "ESD"}}
        if None not in ids.values() and all(
            maps[a + b].get(ids[a]) == ids[b] for a, b in combinations(VIEWS, 2)
        ):
            yield tuple(ids[v] for v in VIEWS)


def eligible(modules, deps, mapping):
    """Return N callers and their translated S targets in original import order.

    Require at least two internal imports and a match for every target.
    The caller may lack an S match.
    """
    return {
        i: [mapping[j] for j in targets]
        for i, targets in deps.items()
        if modules[i].view == 0
        and len(targets) >= MIN_INTERNAL_IMPORTS
        and all(j in mapping for j in targets)
    }


def ordered(values):
    """Return whether adjacent values are nondecreasing, allowing ties."""
    return all(a <= b for a, b in zip(values, values[1:]))


def sorted_list(modules, ids):
    """Return whether the supplied module IDs are in lexical order by name."""
    return ordered([modules[i].rank for i in ids])


def import_lists(modules, deps, mapping):
    """Yield one import summary per N caller, including ineligible lists.

    Each row gives the N and S IDs, internal and unmatched target counts,
    eligibility, and sort flags before and after substitution. Missing IDs
    and inapplicable sort flags use -1.
    """
    lists = eligible(modules, deps, mapping)
    for i, targets in deps.items():
        if modules[i].view == 0:
            yield (
                i,
                mapping.get(i, -1),
                len(targets),
                sum(t not in mapping for t in targets),
                int(i in lists),
                int(sorted_list(modules, targets)) if i in lists else -1,
                int(sorted_list(modules, lists[i])) if i in lists else -1,
            )


def alternate(deps, caller, target):
    """Find a shortest path from caller to target without their direct edge.

    Search breadth-first in import order. Return the full path of file IDs
    including both endpoints, or an empty list if no such path exists.
    """
    queue = deque([[caller, v] for v in deps[caller] if v != target])
    seen = {caller}
    while queue:
        path = queue.popleft()
        last = path[-1]
        if last == target:
            return path
        if last not in seen:
            seen.add(last)
            queue.extend(path + [v] for v in deps[last])
    return []


def exceptions(modules, deps, mapping):
    """Yield extra imports and alternate paths for lists unsorted after substitution.

    Check for the S partner's entire sorted import list as a prefix. Emit one
    row per trailing target with a one-based position, or one row with prefix
    length -1 when the partner's list is missing, unsorted or not a prefix.
    """
    for caller, translated in eligible(modules, deps, mapping).items():
        if sorted_list(modules, translated):
            continue
        partner = mapping.get(caller, -1)
        prefix = deps.get(partner, [])
        if not prefix or not sorted_list(modules, prefix) or prefix != translated[: len(prefix)]:
            # No sorted prefix. This includes an exact match to an unsorted S list.
            yield (caller, partner, -1, -1, -1, -1, "")
            continue
        for index in range(len(prefix), len(translated)):
            target = deps[caller][index]
            route = alternate(deps, caller, target)
            yield (
                caller,
                partner,
                len(prefix),
                index + 1,
                target,
                mapping[target],
                " ".join(map(str, route)),
            )


def shuffle_paths(modules, deps, mapping):
    """Yield the sorted list count for each of 500 seeded name permutations.

    Shuffle ranks within S folders and leaf length bands. Every caller uses
    the same reassigned rank for a given target within a trial.
    """
    rng = Random(8872026)
    bins = defaultdict(list)
    for j in mapping.values():
        bins[modules[j].folder, modules[j].band].append(j)
    lists = eligible(modules, deps, mapping)
    for _ in range(500):
        ranks = {}
        for group in bins.values():
            names = [modules[j].rank for j in group]
            rng.shuffle(names)
            ranks.update(zip(group, names))
        yield sum(ordered([ranks[j] for j in targets]) for targets in lists.values())


def analyze_graph(tmp: Path, local: Path, out: Path):
    """Write graph measurements and return the bidirectional standard matches.

    Store named pairs in local and numeric tables in out. The tables include
    the candidate pool, import lists, alternate paths and shuffle counts.
    """
    names = collect(tmp, local, out)
    modules, deps = load_graph(out)
    selected = list(reciprocal(modules, numbers(out / "candidates.tsv")))
    maps = pair_maps(modules, selected)
    write(
        local / "pairs.tsv",
        "left right shared dice left_module right_module",
        (
            (i, j, shared, round(score, 6), names[i], names[j])
            for i, j, shared, score in selected
            if shared >= 4 and score >= 0.50
        ),
    )
    write(
        out / "import_lists.tsv",
        "N S internal unmatched eligible sorted_before sorted_after",
        import_lists(modules, deps, maps["NS"]),
    )
    write(
        out / "exceptions.tsv",
        "N S prefix position target_N target_S alternate_N_path",
        exceptions(modules, deps, maps["NS"]),
    )
    write(
        out / "order_trials.tsv",
        "trial sorted_lists",
        enumerate(shuffle_paths(modules, deps, maps["NS"])),
    )
    return maps
