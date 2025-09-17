
#!/usr/bin/env python3
"""
prepare_github_projects.py

Create a clean `github_projects.csv` for GHAminer from Hydrangea's `application.csv`.

- Input: application.csv (must include a column named `url` OR the script will try to guess it)
- Output 1: github_projects.csv (NO HEADER, full GitHub repo URLs, one per line)
- Output 2: projects_report.csv (status audit trail with reasons for exclusions / canonical names)

Acceptance policy (configurable):
  * Accept a repo if it has EITHER:
      - at least `--min-runs` workflow runs (repo-level OR per-workflow), OR
      - (optionally) has workflows but zero runs AND you pass `--accept-workflows-no-runs`
  * Skip non-GitHub, missing/private (404), or those without workflows AND without runs.

Other features:
  * Normalize to canonical GitHub repo URL (owner/repo), follow multi-hop moves
  * Browser-style fallback for redirects
  * Clear report notes: workflows count, runs count, and reason

Usage:
  python prepare_github_projects.py --input application.csv --out github_projects.csv --report projects_report.csv --token YOUR_TOKEN --min-runs 1
"""
import argparse
import csv
import os
import re
import sys
import time
from typing import Optional, Tuple, List

import requests

GITHUB_API = "https://api.github.com"

def parse_args():
    ap = argparse.ArgumentParser(description="Prepare github_projects.csv for GHAminer.")
    ap.add_argument("--input", "-i", required=True, help="Path to Hydrangea application.csv")
    ap.add_argument("--out", "-o", default="github_projects.csv", help="Output CSV for GHAminer (NO HEADER)")
    ap.add_argument("--report", "-r", default="projects_report.csv", help="Audit report CSV (WITH header)")
    ap.add_argument("--token", "-t", default=os.getenv("GITHUB_TOKEN"), help="GitHub token (or set env GITHUB_TOKEN)")
    ap.add_argument("--timeout", type=int, default=20, help="HTTP timeout seconds")
    ap.add_argument("--sleep", type=float, default=0.4, help="Sleep between API calls to be nice to rate limits")
    ap.add_argument("--min-runs", type=int, default=1, help="Minimum number of runs required to accept a repo")
    ap.add_argument("--accept-workflows-no-runs", action="store_true",
                    help="Accept repos that have workflows but zero runs (not recommended)")
    return ap.parse_args()

def warn(msg: str):
    sys.stderr.write(f"[WARN] {msg}\n")
    sys.stderr.flush()

def info(msg: str):
    sys.stderr.write(f"[INFO] {msg}\n")
    sys.stderr.flush()

def is_github_url(url: str) -> bool:
    return bool(re.match(r"^https?://(www\.)?github\.com/[^/]+/[^/]+/?$", url.strip()))

def to_owner_repo(url: str):
    m = re.match(r"^https?://(www\.)?github\.com/([^/]+)/([^/]+)/?$", url.strip())
    if not m:
        return None
    owner, repo = m.group(2), m.group(3)
    return owner, repo

def to_repo_url(owner: str, repo: str) -> str:
    return f"https://github.com/{owner}/{repo}"

def gh_get(path: str, token: str, timeout: int, allow_redirects: bool=False):
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{GITHUB_API}{path}"
    resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=allow_redirects)
    return resp

def web_get(url: str, timeout: int):
    headers = {"User-Agent": "github-miner/1.0"}
    return requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)

def resolve_repo(owner: str, repo: str, token: str, timeout: int, sleep_s: float, max_hops: int=3):
    """
    Returns (canonical_owner, canonical_repo, reason)
    reason == "ok" when usable
    Handles up to max_hops API redirects and a browser-style fallback.
    """
    cur_owner, cur_repo = owner, repo
    for _ in range(max_hops):
        resp = gh_get(f"/repos/{cur_owner}/{cur_repo}", token, timeout)
        if resp.status_code == 200:
            data = resp.json()
            return data["owner"]["login"], data["name"], "ok"
        if resp.status_code == 301:
            loc = resp.headers.get("Location", "")
            m = re.search(r"/repos/([^/]+)/([^/?#]+)", loc)
            if m:
                cur_owner, cur_repo = m.group(1), m.group(2)
                time.sleep(sleep_s)
                continue
        if resp.status_code == 404:
            # Try browser-style follow on the public URL as a fallback
            public = to_repo_url(cur_owner, cur_repo)
            w = web_get(public, timeout)
            if w.status_code == 200:
                final = w.url
                m = re.match(r"^https?://github\.com/([^/]+)/([^/]+)/?$", final)
                if m:
                    cur_owner, cur_repo = m.group(1), m.group(2)
                    verify = gh_get(f"/repos/{cur_owner}/{cur_repo}", token, timeout)
                    if verify.status_code == 200:
                        data = verify.json()
                        return data["owner"]["login"], data["name"], "ok"
            return None, None, "not_found_or_private"
        time.sleep(sleep_s)
    return None, None, "redirect_without_target"

def get_workflows(owner: str, repo: str, token: str, timeout: int):
    # Return list of workflows (first page up to 100)
    resp = gh_get(f"/repos/{owner}/{repo}/actions/workflows?per_page=100", token, timeout)
    if resp.status_code == 200:
        data = resp.json()
        return data.get("workflows", []), int(data.get("total_count", 0)), "workflows_ok"
    if resp.status_code == 404:
        return [], 0, "workflows_404"
    return [], 0, f"workflows_http_{resp.status_code}"

def get_repo_runs_count(owner: str, repo: str, token: str, timeout: int):
    resp = gh_get(f"/repos/{owner}/{repo}/actions/runs?per_page=1", token, timeout)
    if resp.status_code == 200:
        data = resp.json()
        return int(data.get("total_count", 0)), "runs_ok"
    if resp.status_code == 404:
        return 0, "runs_404"
    return 0, f"runs_http_{resp.status_code}"

def get_workflow_runs_count(owner: str, repo: str, workflow_id: int, token: str, timeout: int):
    resp = gh_get(f"/repos/{owner}/{repo}/actions/workflows/{workflow_id}/runs?per_page=1", token, timeout)
    if resp.status_code == 200:
        data = resp.json()
        return int(data.get("total_count", 0)), "wf_runs_ok"
    if resp.status_code == 404:
        return 0, "wf_runs_404"
    return 0, f"wf_runs_http_{resp.status_code}"

def has_enough_activity(owner: str, repo: str, token: str, timeout: int, min_runs: int, accept_workflows_no_runs: bool):
    """
    Accept a repo if:
      - repo-level runs >= min_runs, OR
      - any workflow's runs >= min_runs, OR
      - (optional) workflows exist AND accept_workflows_no_runs is True
    Returns (accept: bool, reason: str, wf_count: int, runs_total: int, any_wf_runs: int)
    """
    workflows, wf_total, wf_note = get_workflows(owner, repo, token, timeout)

    # Repo-level runs
    runs_total, runs_note = get_repo_runs_count(owner, repo, token, timeout)
    if runs_total >= min_runs:
        return True, "repo_runs_ok", wf_total, runs_total, 0

    # Per-workflow runs fallback (only check first 100 workflows)
    any_wf_runs = 0
    if wf_total > 0:
        for wf in workflows:
            wf_id = wf.get("id")
            if wf_id is None:
                continue
            wf_runs, note = get_workflow_runs_count(owner, repo, wf_id, token, timeout)
            any_wf_runs = max(any_wf_runs, wf_runs)
            if wf_runs >= min_runs:
                return True, "wf_runs_ok", wf_total, runs_total, any_wf_runs

    if wf_total > 0 and accept_workflows_no_runs:
        return True, "workflows_no_runs_accepted", wf_total, runs_total, any_wf_runs

    reason = f"insufficient_activity(wf={wf_total},{wf_note};repo_runs={runs_total},{runs_note};wf_runs_any={any_wf_runs})"
    return False, reason, wf_total, runs_total, any_wf_runs

def load_urls_from_application_csv(path: str):
    urls = []
    with open(path, newline="", encoding="utf-8") as f:
        sample = f.read(2048)
        f.seek(0)
        has_header = "url" in sample.splitlines()[0].lower()
        reader = csv.DictReader(f) if has_header else csv.reader(f)
        if has_header:
            for row in reader:
                u = (row.get("url") or "").strip()
                if u:
                    urls.append(u)
        else:
            for row in reader:
                if not row:
                    continue
                candidate = row[0].strip()
                if candidate:
                    urls.append(candidate)
    return urls

def main():
    args = parse_args()
    token = args.token
    if not token:
        warn("No --token provided and GITHUB_TOKEN not set. You may hit rate limits or fail on private repos.")

    urls = load_urls_from_application_csv(args.input)
    info(f"Loaded {len(urls)} URL candidates from {args.input}")

    report_rows = []
    accepted = []

    seen = set()
    urls = [u for u in urls if u and not (u in seen or seen.add(u))]

    for i, url in enumerate(urls, 1):
        if i % 20 == 0:
            info(f"Processing {i}/{len(urls)}")

        if not is_github_url(url):
            report_rows.append({"input_url": url, "status": "skip_non_github", "final_url": "", "note": ""})
            continue

        owner_repo = to_owner_repo(url)
        if not owner_repo:
            report_rows.append({"input_url": url, "status": "skip_malformed", "final_url": "", "note": ""})
            continue

        owner, repo = owner_repo
        can_owner, can_repo, reason = resolve_repo(owner, repo, token, args.timeout, args.sleep)
        if reason != "ok" or not can_owner or not can_repo:
            report_rows.append({"input_url": url, "status": "skip_unavailable", "final_url": "", "note": reason})
            time.sleep(args.sleep)
            continue

        accept, why, wf_count, runs_total, any_wf_runs = has_enough_activity(
            can_owner, can_repo, token, args.timeout, args.min_runs, args.accept_workflows_no_runs
        )
        final_url = to_repo_url(can_owner, can_repo)
        if not accept:
            report_rows.append({
                "input_url": url,
                "status": "skip_insufficient_activity",
                "final_url": final_url,
                "note": why
            })
            time.sleep(args.sleep)
            continue

        accepted.append(final_url)
        report_rows.append({
            "input_url": url,
            "status": "accepted",
            "final_url": final_url,
            "note": f"{why};workflows={wf_count};repo_runs={runs_total};wf_runs_any={any_wf_runs}"
        })
        time.sleep(args.sleep)

    with open(args.out, "w", encoding="utf-8", newline="") as f:
        for u in accepted:
            f.write(u + "\n")

    with open(args.report, "w", encoding="utf-8", newline="") as f:
        fieldnames = ["input_url", "status", "final_url", "note"]
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(report_rows)

    info(f"Wrote {len(accepted)} repos to {args.out}")
    info(f"Wrote report with {len(report_rows)} rows to {args.report}")

if __name__ == "__main__":
    main()
