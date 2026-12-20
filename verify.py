"""Validate the numeric tables and recompute their summary without source archives.

Both the offline check and the full rebuild use these calculations. File labels
are N (GRH), E (embedded resolution), S (standalone resolution) and D (arithmetic).
"""

import json
import sys
from collections import Counter, defaultdict
from statistics import median
from typing import NamedTuple

from archives import INPUTS, ROOT, digest
from matching import (
    MIN_INTERNAL_IMPORTS,
    VIEWS,
    eligible,
    exceptions,
    import_lists,
    load_graph,
    numbers,
    pair_maps,
    quartets,
    reciprocal,
    rows,
    shuffle_paths,
    sorted_list,
)

REFERENCE = ROOT / "reference"
"""Directory containing the distributed tables and summary.json."""

TABLES = (
    "modules",
    "candidates",
    "edges",
    "import_lists",
    "exceptions",
    "order_trials",
    "blocks",
    "widths",
    "codes",
    "width_trials",
)
"""Table stems in the order used to report differences after a rebuild."""


def require(condition, why):
    """Raise ValueError with the supplied diagnostic when a table check fails."""
    if not condition:
        raise ValueError(why)


def check_distribution():
    """Verify the SHA-256 digest of every file listed in the package manifest."""
    for line in (ROOT / "SHA256SUMS").read_text(encoding="utf8").splitlines():
        expected, name = line.split("  ", 1)
        require(digest(ROOT / name) == expected, f"Distribution checksum mismatch in {name}")


def range_stats(values):
    """Return the minimum, median and maximum of exactly 500 trial outcomes."""
    require(len(values) == 500, "Expected 500 trials")
    return {"minimum": min(values), "median": median(values), "maximum": max(values)}


def order_counts(modules, deps, ns):
    """Count eligible N import lists sorted before and after mapping their targets to S."""
    lists = eligible(modules, deps, ns)
    return {
        "pairs": len(ns),
        "eligible": len(lists),
        "ordered_before": sum(sorted_list(modules, deps[i]) for i in lists),
        "ordered_after": sum(sorted_list(modules, targets) for targets in lists.values()),
    }


def list_metrics(out, modules, deps, ns, lists):
    """Validate import_lists.tsv and measure changes in order and target reuse.

    Each eligible caller counts at most once for each distinct N target it imports.
    """
    newly_ordered = sum(
        not sorted_list(modules, deps[i]) and sorted_list(modules, targets)
        for i, targets in lists.items()
    )
    require(
        list(numbers(out / "import_lists.tsv")) == list(import_lists(modules, deps, ns)),
        "File-level eligibility or sorting results differ",
    )
    counts = Counter(v for i in lists for v in set(deps[i]))
    return {
        "newly_ordered": newly_ordered,
        "distinct_targets": len(counts),
        "most_callers_per_target": max(counts.values()),
        "eligible_with_matched_caller": sum(i in ns for i in lists),
    }


def exception_metrics(out, modules, deps, ns, lists):
    """Verify unsorted list prefixes and alternate paths against exceptions.tsv.

    Count affected callers once per list and extra imports once per table row.
    A prefix of -1 marks a caller without a matching sorted prefix.
    """
    extras = list(exceptions(modules, deps, ns))
    require(
        list(rows(out / "exceptions.tsv")) == [list(map(str, r)) for r in extras],
        "Indirect path or sorted prefix mismatch",
    )
    return {
        "exceptions": len({r[0] for r in extras}),
        "exceptions_with_sorted_prefix": len({r[0] for r in extras if r[2] >= 0}),
        "exceptions_matching_unsorted_partner": sum(
            prefix == -1 and lists[i] == deps.get(partner) for i, partner, prefix, *_ in extras
        ),
        "extra_imports": sum(r[3] >= 0 for r in extras),
        "extras_with_alternate_path": sum(bool(r[6]) for r in extras),
    }


def import_metrics(out):
    """Recompute import statistics and return them with the standard file pair maps.

    Read candidates and dependencies from the table directory. Compare the three
    thresholds, then check eligibility, exceptions and shuffles at the standard one.
    """
    modules, deps = load_graph(out)
    n = [i for i, m in modules.items() if m.view == 0]
    stats = {
        "files": len(n),
        "internal_imports": sum(len(deps[i]) for i in n),
        "at_least_two": sum(len(deps[i]) >= MIN_INTERNAL_IMPORTS for i in n),
    }
    selected = list(reciprocal(modules, numbers(out / "candidates.tsv")))
    for label, minimum, threshold in [("strict", 8, 0.7), ("relaxed", 2, 0)]:
        matches = pair_maps(modules, selected, minimum, threshold)
        stats[label] = order_counts(modules, deps, matches["NS"])
    maps = pair_maps(modules, selected)
    ns = maps["NS"]
    stats["standard"] = order_counts(modules, deps, ns)
    lists = eligible(modules, deps, ns)
    stats.update(list_metrics(out, modules, deps, ns, lists))
    stats.update(exception_metrics(out, modules, deps, ns, lists))
    require(
        stats["exceptions"] == len(lists) - stats["standard"]["ordered_after"],
        "Not all unsorted lists are accounted for",
    )
    controls = list(shuffle_paths(modules, deps, ns))
    require(
        list(numbers(out / "order_trials.tsv")) == list(enumerate(controls)),
        "Order permutations differ",
    )
    stats["ordered_under_shuffling"] = range_stats(controls)
    return stats, maps


class Block(NamedTuple):
    """One row of blocks.tsv, with -1 for unavailable four-way fields."""

    number: int
    """Zero-based N–S block ID used to join widths.tsv."""
    quartet: int
    """Zero-based index among four-way block matches."""
    n: int
    """File ID in the GRH tree."""
    e: int
    """File ID in the embedded resolution tree."""
    s: int
    """File ID in the standalone resolution tree."""
    d: int
    """File ID in the arithmetic tree."""
    n_line: int
    """One-based starting line in the GRH file."""
    e_line: int
    """One-based starting line in the embedded resolution file."""
    s_line: int
    """One-based starting line in the standalone resolution file."""
    d_line: int
    """One-based starting line in the arithmetic file."""
    tokens: int
    """Number of aligned tokens in each matched block."""
    same_gaps: int
    """One if the whitespace preceding every N and S token agrees, zero otherwise."""
    n_name: int
    """Spelling ID of the final GRH heading word."""
    e_name: int
    """Spelling ID of the final embedded resolution heading word."""
    s_name: int
    """Spelling ID of the final standalone resolution heading word."""
    d_name: int
    """Spelling ID of the final arithmetic heading word."""
    len_n: int
    """Length of the final GRH heading word in Unicode code points."""
    len_s: int
    """Length of the final standalone resolution heading word in Unicode code points."""


def load_blocks(out, maps, groups):
    """Return all blocks and the four-way subset in table order.

    Check consecutive IDs, the 32-token minimum and agreement with the N–S
    file map and the set of four-way file groups.
    """
    blocks = [Block(*r) for r in numbers(out / "blocks.tsv")]
    four = [b for b in blocks if b.quartet >= 0]
    require(
        all(
            b.number == i and b.tokens >= 32 and maps["NS"][b.n] == b.s
            for i, b in enumerate(blocks)
        ),
        "Invalid block order, size or pairing",
    )
    require(
        all(b.quartet == i and (b.n, b.e, b.s, b.d) in groups for i, b in enumerate(four)),
        "A four-way block lacks consistent file pairings",
    )
    return blocks, four


def load_widths(out, block_count):
    """Read paired widths by block ID, checking block coverage and line offsets."""
    widths = defaultdict(list)
    for number, offset, a, b in numbers(out / "widths.tsv"):
        require(offset == len(widths[number]), "Line offsets must be consecutive")
        widths[number].append((a, b))
    require(set(widths) == set(range(block_count)), "Missing or unexpected block widths")
    return widths


def summarize_widths(sample, widths):
    """Count lines over 100 characters and find maximum widths in a block sample.

    Each width pair records the original N line and the same line with S tokens.
    """
    lines = [pair for b in sample for pair in widths[b.number]]
    return {
        "blocks": len(sample),
        "lines": len(lines),
        "blocks_with_long_lines_before": sum(
            any(a > 100 for a, _ in widths[b.number]) for b in sample
        ),
        "over_100_before": sum(a > 100 for a, _ in lines),
        "over_100_after": sum(b > 100 for _, b in lines),
        "max_before": max(a for a, _ in lines),
        "max_after": max(b for _, b in lines),
    }


def width_metrics(out, maps):
    """Return layout statistics and the four-way blocks used for name comparisons.

    Validate the recorded width trials against the expected sequence of IDs
    and require the same numbers of shuffled pairs and affected lines in every trial.
    """
    groups = set(quartets(maps))
    blocks, four = load_blocks(out, maps, groups)
    gaps = [b for b in four if b.same_gaps]
    widths = load_widths(out, len(blocks))
    trials = list(numbers(out / "width_trials.tsv"))
    require([r[0] for r in trials] == list(range(500)), "Width trial IDs differ")
    sizes = {(p, k) for _, p, k, _ in trials}
    require(len(sizes) == 1, "Width trials have inconsistent pair or line counts")
    pairs, lines = sizes.pop()
    return {
        "four_way_file_groups": len(groups),
        "with_block_matches": len({b.n for b in four}),
        "four_way": summarize_widths(four, widths),
        "four_way_identical_gaps": summarize_widths(gaps, widths),
        "two_way": summarize_widths(blocks, widths),
        "shuffled_pairs": pairs,
        "affected_lines": lines,
        "over_100_under_shuffling": range_stats([r[-1] for r in trials]),
    }, four


def code_readings(out):
    """Separate arithmetic code readings from test cases in codes.tsv.

    All rows have matching N and E words. Index readings by D code, matching
    N and S word, and S file. Keep rows where N and S differ as test cases.
    """
    known = defaultdict(lambda: defaultdict(set))
    tests = []
    for code, file, n, s, count in numbers(out / "codes.tsv"):
        if n == s:
            known[code][s].add(file)
        else:
            tests.append((code, file, n, s, count))
    return known, tests


def code_metrics(out):
    """Count distinct D codes and occurrences with one reading from other S files.

    Classify each testable occurrence by whether its reading matches S, N or neither.
    """
    known, tests = code_readings(out)
    read_codes, predictions = set(), Counter()
    for code, file, n, s, count in tests:
        guesses = [word for word, files in known[code].items() if files - {file}]
        if len(guesses) != 1:
            continue
        read_codes.add(code)
        word = guesses[0]
        label = "S" if word == s else "N" if word == n else "other"
        predictions[label] += count
    return {
        "candidate_D_codes": len({r[0] for r in tests}),
        "readable_elsewhere": len(read_codes),
        "occurrences_supporting_S": predictions["S"],
        "occurrences_supporting_N": predictions["N"],
        "occurrences_supporting_other": predictions["other"],
    }


def name_metrics(out, four):
    """Combine four-way heading counts with arithmetic code counts.

    Group N spellings by S heading word and S file to count variation within
    individual files and across files separately.
    """
    by_name = defaultdict(lambda: defaultdict(set))
    for b in four:
        by_name[b.s_name][b.s].add(b.n_name)
    repeated = [v for v in by_name.values() if len(v) > 1]
    return {
        "headings_changed": sum(b.n_name != b.s_name for b in four),
        "headings_longer_in_N": sum(b.len_n > b.len_s for b in four),
        "repeated_S_headings": len(repeated),
        "multiple_N_spellings_across_files": sum(
            len(set().union(*v.values())) > 1 for v in repeated
        ),
        "multiple_N_spellings_within_file": sum(
            any(len(z) > 1 for z in v.values()) for v in by_name.values()
        ),
        **code_metrics(out),
    }


def calculate(out):
    """Validate the tables in the given directory and return the summary.json data."""
    imports, maps = import_metrics(out)
    widths, four = width_metrics(out, maps)
    return {
        "inputs": {
            "archives": len(INPUTS),
            "lean_files": sum(item["lean_files"] for item in INPUTS),
        },
        "standard_file_pairs": {
            a + b: len(maps[a + b]) for i, a in enumerate(VIEWS) for b in VIEWS[i + 1 :]
        },
        "imports": imports,
        "layout": widths,
        "names": name_metrics(out, four),
    }


def confirm(out, result):
    """Raise ValueError if any table digest or computed total differs from the reference."""
    expected = json.loads((REFERENCE / "summary.json").read_text(encoding="utf-8"))
    differences = [
        name for name in TABLES if digest(out / f"{name}.tsv") != digest(REFERENCE / f"{name}.tsv")
    ]
    require(not differences, f"Different tables: {', '.join(differences)}. See {out}")
    require(expected == result, "Totals do not match reference/summary.json")


def print_summary(result):
    """Print the import counts and both line-width comparisons from a calculated summary."""
    info = result["imports"]
    ordered = info["standard"]
    key = result["layout"]["four_way"]
    same = result["layout"]["four_way_identical_gaps"]
    print(
        f"Imports  {info['files']} files, {info['at_least_two']} with at least two "
        f"internal targets, {ordered['eligible']} eligible. "
        f"Sorted lists {ordered['ordered_before']} -> {ordered['ordered_after']}."
        f" {info['newly_ordered']} newly sorted."
    )
    print(
        f"Exceptions  {info['exceptions_with_sorted_prefix']} of {info['exceptions']} "
        "have sorted prefixes. Exact matches to unsorted partner lists: "
        f"{info['exceptions_matching_unsorted_partner']}. "
        f"{info['extras_with_alternate_path']} of {info['extra_imports']} extras have other routes."
    )
    print(f"Layout  {same['blocks']:,} of {key['blocks']:,} blocks have identical gaps.")
    for label, sample in [("N-S", result["layout"]["two_way"]), ("Four-way", key)]:
        print(
            f"{label}  {sample['lines']:,} lines, "
            f"{sample['over_100_before']:,} -> {sample['over_100_after']:,} over 100. "
            f"Maximum {sample['max_before']} -> {sample['max_after']}."
        )


def main():
    """Verify the offline package, print the totals and compare them to summary.json."""
    check_distribution()
    measurements = calculate(REFERENCE)
    print_summary(measurements)
    confirm(REFERENCE, measurements)
    print("PASS  Package checksums and offline calculations agree.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        sys.exit(f"FAIL  {exc}")
