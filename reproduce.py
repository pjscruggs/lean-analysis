"""Rebuild the comparison tables from the release archives."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

if sys.version_info < (3, 10):
    sys.exit("Python 3.10 or newer is required.")

from archives import ROOT, prepare
from capture import capture
from declarations import analyze_blocks
from examples import show
from matching import analyze_graph
from verify import calculate, check_distribution, confirm, print_summary


def compiler() -> Path:
    """Find a C++20 compiler driver, honoring CXX when set.

    Return an absolute path that preserves the driver name. Resolving a
    clang++ symlink can switch the driver to clang and change linker defaults.
    Raise OSError if no requested or default executable is available.
    """
    requested = os.environ.get("CXX")
    candidates = [requested] if requested else ["c++", "g++", "clang++", "cl", "clang-cl"]
    for name in candidates:
        path = shutil.which(name)
        if path:
            return Path(path).absolute()
    raise OSError("Put a C++20 compiler on PATH or set CXX to its executable.")


def build_scanner(tmp: Path) -> Path:
    """Compile scan.cpp in the scratch directory and return its executable path.

    Use relative filenames for the compiler's input and output. A failed build
    propagates CalledProcessError before any archives are downloaded.
    """
    cxx = compiler()
    program = tmp / ("scan" + (sysconfig.get_config_var("EXE") or ""))
    shutil.copyfile(ROOT / "scan.cpp", tmp / "scan.cpp")
    if cxx.stem.lower() in {"cl", "clang-cl"}:
        flags = ["/nologo", "/std:c++20", "/EHsc", "/O2", "/utf-8", f"/Fe:{program.name}"]
    else:
        flags = ["-std=c++20", "-O3", "-o", program.name]
    print(f"Compiling the scanner with {cxx}", flush=True)
    subprocess.run([cxx, *flags, "scan.cpp"], cwd=tmp, check=True)
    return program


def parse_args() -> argparse.Namespace:
    """Parse command options and validate the external work and archive paths."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--work",
        type=Path,
        default=Path.home() / "lean-replication-work",
        help="directory for inputs and results (defaults to lean-replication-work under home)",
    )
    parser.add_argument(
        "--offline", action="store_true", help="require all 23 archives to be present"
    )
    parser.add_argument(
        "--download-only", action="store_true", help="obtain and verify inputs, then exit"
    )
    parser.add_argument(
        "--examples", action="store_true", help="show selected local source lines in the terminal"
    )
    parser.add_argument(
        "--measure-only",
        action="store_true",
        help="measure from archives without reading the reference files or SHA256SUMS",
    )
    args = parser.parse_args()
    args.work = args.work.expanduser().resolve()
    if args.work.is_relative_to(ROOT) or (args.work / "inputs").resolve().is_relative_to(ROOT):
        parser.error("Choose a working directory outside the distribution.")
    if args.examples and args.download_only:
        parser.error("--examples needs a full rebuild")
    return args


def rebuild(args: argparse.Namespace, tmp: Path) -> Path:
    """Run the scanner and measurements, returning the new output directory.

    Keep compiled code and concatenated source bytes in tmp. Save the catalog,
    numeric tables and summary under the run directory before checking them
    against the reference or printing examples.
    """
    program = build_scanner(tmp)
    inputs = args.work / "inputs"
    prepare(inputs, args.offline)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=args.work))
    local, out = run / "local", run / "results"
    local.mkdir()
    out.mkdir()
    print(f"Results directory: {run}", flush=True)
    count = capture(inputs, tmp, local)
    print("Fingerprinting source and finding candidate pairs.", flush=True)
    subprocess.run([program], cwd=tmp, check=True)
    print("Comparing modules, import order and indirect paths.", flush=True)
    maps = analyze_graph(tmp, local, out)
    print("Aligning declarations and measuring widths.", flush=True)
    analyze_blocks(tmp, local, out, maps)
    result = calculate(out)
    result["inputs"]["lean_files"] = count
    (out / "summary.json").write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf8", newline="\n"
    )
    print_summary(result)
    if not args.measure_only:
        confirm(out, result)
    if args.examples:
        show(tmp, local, out, maps)
    return run


def main() -> None:
    """Prepare the input cache or run the comparison in a temporary workspace.

    Skip package checks in measurement-only mode. The temporary directory
    is removed on exit, leaving the input cache and each run's output intact.
    """
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    args = parse_args()
    if not args.measure_only:
        check_distribution()
    print(f"External work directory: {args.work}", flush=True)
    if args.download_only:
        prepare(args.work / "inputs", args.offline)
        print("All 23 input archives verified.")
        return

    args.work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="scratch-", dir=args.work) as scratch:
        run = rebuild(args, Path(scratch))
    if args.measure_only:
        print(f"\nMeasured without reference files. Results in {run}")
    else:
        print(f"\nPASS  All numeric tables and totals match the reference. Results in {run}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        sys.exit(f"FAIL  {exc}")
