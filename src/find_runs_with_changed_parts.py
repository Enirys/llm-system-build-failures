
#!/usr/bin/env python3
import argparse
import csv
import os
import sys
import zipfile
from pathlib import Path

def in_zip_txts(zip_path):
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [n for n in zf.namelist() if not n.endswith('/')]
            txts = [os.path.basename(n) for n in names if n.lower().endswith('.txt')]
            return txts
    except zipfile.BadZipFile:
        return None

def main():
    p = argparse.ArgumentParser(description="Find runs whose only .txt log is 0_get-changed-parts.txt")
    p.add_argument("logs_dir", nargs="?", default=".", help="Directory containing ZIPs (default: current dir)")
    p.add_argument("--pattern", default="0_get-changed-parts.txt", help="Target filename to match (default: 0_get-changed-parts.txt)")
    p.add_argument("--out", default="builds_with_changed_parts.csv", help="Output CSV path")
    args = p.parse_args()

    logs_dir = Path(args.logs_dir)
    pattern_lower = args.pattern.lower()

    zips = sorted([p for p in logs_dir.rglob("*.zip") if p.is_file()])
    print(f"Scanning {len(zips)} zip(s) under {logs_dir} ...", file=sys.stderr)

    results = []
    for zp in zips:
        txts = in_zip_txts(zp)
        if txts is None:
            print(f"[WARN] Skipping bad zip: {zp}", file=sys.stderr)
            continue

        txts_lower = [t.lower() for t in txts]
        # Condition: ONLY one .txt and it is the target file
        if len(txts_lower) == 1 and os.path.basename(txts_lower[0]) == pattern_lower:
            build_id = zp.stem  # assume ZIP filename is the build/run id
            results.append((build_id, str(zp), txts[0]))

    # Print nicely
    print("\nBuild IDs matching condition:\n")
    for build_id, _, _ in results:
        print(build_id)

    # Write CSV
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["build_id", "zip_path", "txt_inside"])
        w.writerows(results)

    print(f"\nWrote {len(results)} row(s) to {out_path}")
    if not results:
        print("No matches found. If you want a looser match (ZIP contains the target file, not necessarily only that file), run with --loose.", file=sys.stderr)

if __name__ == "__main__":
    main()
