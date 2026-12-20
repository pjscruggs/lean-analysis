# Comparing three Lean releases

Compare module names, import order and line lengths in the GRH, resolution of singularities and arithmetic releases.

[Results](FINDINGS.md) · [Methods and tables](METHODS.md) · [Input manifest](inputs.json) · [Totals](reference/summary.json)

## Check the included tables

Use Python 3.10 or newer. Run these commands from the repository root with your Python executable (`python` or `python3`). No third-party Python packages are required.

```
python -B verify.py
```

This checks the package hashes and recomputes the totals from [reference/](reference/) offline.

## Rebuild from the archives

Use a C++20 compiler with its standard library (GCC, Clang or MSVC). Put the compiler on `PATH` or set `CXX` to its executable. Allow about 525 MB of downloads, 4 GB of disk space and 2 GB of memory.

```
python -B reproduce.py
```

The script verifies 23 archives by size and SHA-256, reads the Lean files as text and rebuilds all ten tables. `PASS` means the tables match byte for byte and the totals agree.

By default, `lean-replication-work` in your home directory holds the cached archives in `inputs/`. Each run writes tables and totals to `run-*/results/` and source paths, names and counts to `run-*/local/`.

| Option | Effect |
| --- | --- |
| `--work PATH` | Use a directory outside this repository. |
| `--download-only` | Download and verify the archives using only Python. |
| `--offline` | Use the 23 archives in `inputs/` with the filenames in the manifest. |
| `--measure-only` | Rebuild without reading `reference/` or `SHA256SUMS`. |
| `--examples` | Print an import list, a long line and a repeated name from the archives. |

Rerun an interrupted download to reuse verified archives. If a cached file fails verification, move it aside and run again.
