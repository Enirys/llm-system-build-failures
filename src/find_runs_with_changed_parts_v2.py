
#!/usr/bin/env python3
# Scan GitHub Actions log ZIPs and report build IDs that contain a step log
# named '0_get-changed-parts.txt'. Flexible matching modes included.
#
# USAGE
# -----
# python find_runs_with_changed_parts_v2.py <logs_dir> \
#   --pattern "0_get-changed-parts.txt" \
#   --mode contains \
#   --case-insensitive \
#   --out builds_with_changed_parts.csv \
#   --emit-ids ids_changed_parts.txt \
#   --print-misses
#
# MODES
# -----
#   only     => ZIP has exactly one .txt AND its basename equals --pattern
#   contains => ZIP contains a file whose basename equals --pattern (recommended)
#
# NOTES
# -----
# - Matching is by basename so nested paths inside the ZIP are handled.
# - Use --case-insensitive if the step file might vary in case.
# - Use --glob to match wildcards (applies to basenames inside the ZIP).
# - Writes both CSV and an optional one-per-line ID text file.

import argparse
import csv
import fnmatch
import os
import sys
import zipfile
from pathlib import Path
from typing import List

def list_txt_basenames(zp: Path) -> List[str]:
    try:
        with zipfile.ZipFile(zp) as zf:
            return [os.path.basename(n) for n in zf.namelist()
                    if not n.endswith('/') and n.lower().endswith('.txt')]
    except zipfile.BadZipFile:
        return []

def matches(name: str, pattern: str, case_insensitive: bool, use_glob: bool) -> bool:
    if case_insensitive:
        name_cmp = name.lower()
        patt_cmp = pattern.lower()
    else:
        name_cmp = name
        patt_cmp = pattern
    if use_glob:
        return fnmatch.fnmatch(name_cmp, patt_cmp)
    return name_cmp == patt_cmp

def main():
    p = argparse.ArgumentParser(description="Find run ZIPs that include '0_get-changed-parts.txt'")
    p.add_argument("logs_dir", nargs="?", default=".", help="Directory containing ZIPs (default: current dir)")
    p.add_argument("--pattern", default="0_get-changed-parts.txt", help="Target filename to match (basename only)")
    p.add_argument("--mode", choices=["only", "contains"], default="contains", help="Match mode (default: contains)")
    p.add_argument("--case-insensitive", action="store_true", help="Case-insensitive match")
    p.add_argument("--glob", action="store_true", help="Use shell-style wildcard matching on pattern")
    p.add_argument("--out", default="builds_with_changed_parts.csv", help="Output CSV path")
    p.add_argument("--emit-ids", default="", help="Optional path to write matching build IDs (one per line)")
    p.add_argument("--print-misses", action="store_true", help="Print summary of non-matching zips and their .txt basenames")
    args = p.parse_args()

    logs_dir = Path(args.logs_dir)
    zips = sorted([p for p in logs_dir.rglob("*.zip") if p.is_file()])
    print(f"Scanning {len(zips)} zip(s) under {logs_dir} ...", file=sys.stderr)

    matches_rows = []
    miss_rows = []

    for zp in zips:
        basenames = list_txt_basenames(zp)
        if not basenames:
            miss_rows.append((zp.stem, str(zp), []))
            continue

        # Determine match based on mode
        if args.mode == "only":
            cond = (len(basenames) == 1 and matches(basenames[0], args.pattern, args.case_insensitive, args.glob))
        else:  # contains
            cond = any(matches(bn, args.pattern, args.case_insensitive, args.glob) for bn in basenames)

        if cond:
            matches_rows.append((zp.stem, str(zp), ";".join(basenames)))
        else:
            miss_rows.append((zp.stem, str(zp), basenames))

    # Print matching IDs
    print("\nMatching build IDs:")
    for build_id, _, _ in matches_rows:
        print(build_id)

    # Write CSV of matches
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["build_id", "zip_path", "txt_basenames"])
        w.writerows(matches_rows)

    # Optional: emit plain ID list
    if args.emit_ids:
        Path(args.emit_ids).write_text("\n".join([bid for bid, _, _ in matches_rows]) + ("\n" if matches_rows else ""), encoding="utf-8")

    # Optional: print misses for debugging
    if args.print_misses and miss_rows:
        print("\n--- Non-matching ZIPs (showing .txt basenames inside) ---", file=sys.stderr)
        for build_id, path_str, names in miss_rows[:100]:  # cap output
            print(f"{build_id}: {', '.join(names)}  [{path_str}]", file=sys.stderr)
        if len(miss_rows) > 100:
            print(f"... and {len(miss_rows) - 100} more non-matching zips", file=sys.stderr)

    print(f"\nFound {len(matches_rows)} matching ZIP(s). Wrote CSV to {out_path}")
    if args.emit_ids:
        print(f"Also wrote ID list to {args.emit_ids}")

if __name__ == "__main__":
    main()
