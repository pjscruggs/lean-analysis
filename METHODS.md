# Methods and tables

## Inputs

[inputs.json](inputs.json) lists URLs, assembly order, sizes, SHA-256 hashes and expected file and line counts. [archives.py](archives.py) checks the archives. [capture.py](capture.py) assigns zero-based IDs to regular `.lean` files in archive order, including duplicates. Source line numbers start at one.

| Release | Archives | Lean files | Lines |
| --- | --- | ---: | ---: |
| [Nov 20, 2026 · GRH](https://math.mit.edu/~drew/grh/) | Join parts 01–14 in order | 175,187 | 17,374,215 |
| [Dec 6 · Resolution of singularities](https://www.math.ias.edu/~bhatt/resolutions/) | 8 from a [fixed mirror snapshot](https://github.com/CBirkbeck/resolutionOfSingularities/tree/6658b17c23c2751d3e9affd7ec9cafe98db6a798/imports) | 38,409 | 4,534,001 |
| [Dec 12 · Arithmetic](https://math.mit.edu/~drew/alpoge-anon-claude/) | 14 [original archives](https://math.mit.edu/~drew/alpoge-anon-claude/source/) | 100,481 | 14,588,931 |

The four comparison trees use the module prefixes in [capture.py](capture.py).

| ID | Label | Tree | Modules |
| ---: | --- | --- | ---: |
| 0 | N | GRH | 477 |
| 1 | E | Embedded resolution | 479 |
| 2 | S | Standalone resolution | 481 |
| 3 | D | Arithmetic, distinct modules | 498 |

## File matching

1. [scan.cpp](scan.cpp) keeps the first occurrence of each byte-identical file per release for matching. It records imports separately, skips comments and selected setup lines, masks most words and retains a fixed vocabulary, punctuation and numbers.
2. Hash each 51-token window. Select the minimum of every 27 consecutive hashes, then deduplicate within each file. Drop fingerprints present in more than 12 distinct file representatives across all releases.
3. [matching.py](matching.py) compares files in different trees sharing at least two fingerprints. For fingerprint counts A and B and shared count C, rank partners in each tree by Dice score `2C / (A + B)`, then by C. Keep mutual best matches and discard unresolved ties.
4. Apply the thresholds below. Four-way groups require all six pairings to agree.

| Threshold | Minimum C | Minimum Dice |
| --- | ---: | ---: |
| Relaxed | 2 | 0 |
| Standard (default) | 4 | 0.50 |
| Strict | 8 | 0.70 |

## Import order

Keep imports within the caller’s tree in source order. Require at least two internal N imports and an S match for every target. The caller can be unmatched. Compare full dotted names in case-sensitive Unicode code-point order before and after substitution.

For each unsorted result, check whether the matching S caller’s entire list forms a sorted prefix. For every extra import, remove its direct edge and search the N graph breadth-first for another path.

For 500 trials, shuffle matched S names within groups defined by parent folder and leaf name length divided by five, rounded down. Reuse each assignment across callers. The seed is `8872026`.

## Declarations and widths

[declarations.py](declarations.py) splits text at recognized column-zero declaration headers and setup commands. Trim trailing whitespace and separate tokens from their preceding whitespace. Mask words except decimal numbers and a fixed vocabulary.

Require at least 32 tokens. Match blocks by declaration kind, final heading token position and masked token sequence. Each key must occur exactly once per participating file. Compare N and S alone, then require E and D matches for the four-way sample.

Keep N whitespace and substitute aligned S tokens. Count Unicode code points per line, including indentation and excluding line breaks. A tab counts as one. Compare N and S whitespace separately.

For 500 trials, shuffle S lengths for changed N words with a single S spelling across four-way matches. Group by N length, occurrence count, initial uppercase status and whether S is shorter. Apply one assignment per word across all occurrences. The seed is `419888`.

## Names

Compare the final word of each heading. For each S spelling, count distinct N spellings within and across S files.

Where N and E agree and D matches `[wv][0-9]{6}`, collect readings from positions where S also agrees. For positions where S differs, look up the D code in other S files. If exactly one reading remains, compare it with N and S.

## Tables

[reference/](reference/) contains UTF-8 tab-separated tables. Missing values use `-1`. Paths list space-separated file IDs.

| Table | Contents |
| --- | --- |
| [modules](reference/modules.tsv) | Tree, name rank, folder, length band, canonical ID and fingerprint count |
| [candidates](reference/candidates.tsv) | File pairs and shared fingerprint counts before selection |
| [edges](reference/edges.tsv) | Caller, line and internal target in source order |
| [import lists](reference/import_lists.tsv) | N and S callers, target counts, eligibility and sort flags |
| [exceptions](reference/exceptions.tsv) | Sorted prefix length, extra targets, positions and alternate N paths |
| [blocks](reference/blocks.tsv) | Block and quartet IDs, files, starting lines, token counts, gap equality, heading IDs and lengths |
| [widths](reference/widths.tsv) | Block ID, zero-based line offset and both widths |
| [codes](reference/codes.tsv) | D code ID, S file, N and S word IDs and occurrence count |
| [order trials](reference/order_trials.tsv) | Sorted lists per shuffle |
| [width trials](reference/width_trials.tsv) | Pairs varied, lines affected and lines over 100 per shuffle |

Join widths to blocks on `block`. Filter to `quartet >= 0` for four-way matches. For example, block 3686 at offset 44 measures 208 characters before substitution and 82 after.

[verify.py](verify.py) reselects pairs, checks import lists and paths, repeats the order shuffles and summarizes the stored block, width, code and width-trial data. [reproduce.py](reproduce.py) regenerates all tables, including the width shuffles, from the archives.
