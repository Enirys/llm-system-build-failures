#!/usr/bin/env python3
"""
Download failed GitHub Actions run logs (ZIP) within the last N days,
iterating workflow-by-workflow so busy repos don’t miss older runs.

Writes one CSV with:
  repository, run_link
(only for failed runs whose logs were actually downloadable)

Usage:
  python download_recent_logs_by_workflow.py \
    --projects /path/to/github_projects.csv \
    --token YOUR_GITHUB_TOKEN \
    --days 90 \
    --out logs_available_wf \
    --max-per-repo 1000
"""

import argparse
import csv
import datetime as dt
import os
import re
import sys
import time
from typing import Dict, Any, List, Tuple, Set

import requests

API = "https://api.github.com"


def info(msg: str):
    sys.stderr.write(f"[INFO] {msg}\n")
    sys.stderr.flush()


def warn(msg: str):
    sys.stderr.write(f"[WARN] {msg}\n")
    sys.stderr.flush()


def parse_repo(line: str) -> Tuple[str, str]:
    s = line.strip()
    m = re.match(r"^https?://(www\.)?github\.com/([^/]+)/([^/]+)/?$", s)
    if m:
        return m.group(2), m.group(3)
    m = re.match(r"^([^/]+)/([^/]+)$", s)
    if m:
        return m.group(1), m.group(2)
    raise ValueError(f"Not a GitHub repo: {line!r}")


def gh_get(path: str, token: str, params: Dict[str, Any] = None, timeout: int = 30) -> requests.Response:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return requests.get(f"{API}{path}", headers=headers, params=params or {}, timeout=timeout)


def gh_get_binary(path: str, token: str, timeout: int = 120, stream: bool = True) -> requests.Response:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return requests.get(f"{API}{path}", headers=headers, timeout=timeout, stream=stream)


def sleep_if_ratelimited(resp: requests.Response):
    try:
        remaining = int(resp.headers.get("X-RateLimit-Remaining", "1"))
        reset = int(resp.headers.get("X-RateLimit-Reset", "0"))
    except ValueError:
        return
    if remaining <= 1 and reset > 0:
        delay = max(0, reset - int(time.time()) + 5)
        warn(f"Rate limit near zero; sleeping {delay}s…")
        time.sleep(delay)


def list_workflows_paginated(
    owner: str, repo: str, token: str, max_items: int = 1000, timeout: int = 30
) -> List[Dict[str, Any]]:
    """List all workflows for a repo with pagination."""
    workflows: List[Dict[str, Any]] = []
    page = 1
    while True:
        r = gh_get(f"/repos/{owner}/{repo}/actions/workflows", token, params={"per_page": 100, "page": page}, timeout=timeout)
        if r.status_code != 200:
            sleep_if_ratelimited(r)
            warn(f"Failed to list workflows for {owner}/{repo} page {page}: HTTP {r.status_code}")
            break
        j = r.json()
        batch = j.get("workflows", []) or []
        workflows.extend(batch)
        sleep_if_ratelimited(r)
        if len(batch) < 100 or len(workflows) >= max_items:
            break
        page += 1
    return workflows[:max_items]


def list_recent_runs_for_workflow(
    owner: str, repo: str, workflow_id: int, token: str, since_iso: str, max_pages: int = 400, timeout: int = 30
) -> List[Dict[str, Any]]:
    """
    List runs newest->older for a specific workflow and stop when crossing the since_iso threshold.
    since_iso should be like '2025-05-01T00:00:00Z'
    """
    coll: List[Dict[str, Any]] = []
    page = 1
    while page <= max_pages:
        r = gh_get(
            f"/repos/{owner}/{repo}/actions/workflows/{workflow_id}/runs",
            token,
            params={"per_page": 100, "page": page},
            timeout=timeout,
        )
        if r.status_code != 200:
            sleep_if_ratelimited(r)
            warn(f"List runs failed for {owner}/{repo} workflow {workflow_id} page {page}: HTTP {r.status_code}")
            break
        j = r.json()
        runs = j.get("workflow_runs", []) or []
        if not runs:
            break

        # Runs are newest-first per page. Keep those within window.
        any_newer = False
        for run in runs:
            created = run.get("created_at") or ""
            if created >= since_iso:
                any_newer = True
                coll.append(run)
        sleep_if_ratelimited(r)
        page += 1
        if not any_newer:
            # This page (and older) are outside the window; stop for this workflow.
            break

    return coll


def download_run_logs(owner: str, repo: str, run_id: int, token: str, out_dir: str, timeout: int = 180) -> Tuple[bool, str]:
    """
    Download run-level ZIP logs. Returns (ok, path_or_error).
    200 -> logs available; 410 Gone -> expired; 404 -> permissions/expired.
    """
    r = gh_get_binary(f"/repos/{owner}/{repo}/actions/runs/{run_id}/logs", token, timeout=timeout)
    if r.status_code != 200:
        sleep_if_ratelimited(r)
        return False, f"http_{r.status_code}"
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{run_id}.zip")
    with open(out_path, "wb") as f:
        for chunk in r.iter_content(chunk_size=8192):
            if chunk:
                f.write(chunk)
    return True, out_path


def main():
    ap = argparse.ArgumentParser(description="Download failed run logs by workflow within the last N days.")
    ap.add_argument("--projects", "-p", required=True, help="File with repos (owner/repo or full URL), one per line, no header.")
    ap.add_argument("--token", "-t", default=os.getenv("GITHUB_TOKEN"), help="GitHub token (Actions: read).")
    ap.add_argument("--days", type=int, default=90, help="How many days back to consider (default: 90).")
    ap.add_argument("--out", "-o", default="logs_available_wf", help="Output directory root.")
    ap.add_argument("--max-per-repo", type=int, default=1000, help="Cap number of failed runs to download per repo.")
    ap.add_argument("--max-workflows", type=int, default=1000, help="Pagination cap for workflows per repo.")
    ap.add_argument("--max-pages", type=int, default=400, help="Max pages per workflow (100 runs per page).")
    ap.add_argument("--sleep", type=float, default=0.2, help="Sleep between HTTP calls.")
    args = ap.parse_args()

    token = args.token
    if not token:
        warn("No token provided; you will be very rate-limited.")

    # Compute cutoff timestamp
    since_dt = dt.datetime.utcnow() - dt.timedelta(days=args.days)
    since_iso = since_dt.replace(microsecond=0).isoformat() + "Z"

    # Read repos
    with open(args.projects, "r", encoding="utf-8") as f:
        repos = [ln.strip() for ln in f if ln.strip()]

    os.makedirs(args.out, exist_ok=True)
    csv_path = os.path.join(args.out, "failed_runs_with_logs.csv")

    # Collect rows incrementally to avoid big memory; also de-dupe per repo.
    with open(csv_path, "w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=["repository", "run_link"])
        writer.writeheader()

        for idx, line in enumerate(repos, 1):
            try:
                owner, repo = parse_repo(line)
            except ValueError as e:
                warn(str(e))
                continue

            info(f"[{idx}/{len(repos)}] {owner}/{repo}: listing workflows…")
            workflows = list_workflows_paginated(owner, repo, token, max_items=args.max_workflows)
            if not workflows:
                info("  No workflows found.")
                continue

            repo_dir = os.path.join(args.out, f"{owner}__{repo}")
            logs_dir = os.path.join(repo_dir, "logs")
            os.makedirs(logs_dir, exist_ok=True)

            seen_run_ids: Set[int] = set()
            saved_for_repo = 0

            for wf in workflows:
                wf_id = wf.get("id")
                wf_name = wf.get("name") or wf.get("path") or str(wf_id)
                if not isinstance(wf_id, int):
                    continue

                info(f"  Workflow: {wf_name} (id={wf_id}) → runs since {since_iso}")
                runs = list_recent_runs_for_workflow(
                    owner, repo, wf_id, token, since_iso, max_pages=args.max_pages
                )
                if not runs:
                    continue

                # Newest first from API; filter failures and dedupe
                for run in runs:
                    if saved_for_repo >= args.max_per_repo:
                        break
                    if (run.get("conclusion") or "").lower() != "failure":
                        continue

                    run_id = run.get("id")
                    if run_id is None:
                        continue
                    run_id = int(run_id)
                    if run_id in seen_run_ids:
                        continue
                    seen_run_ids.add(run_id)

                    url = run.get("html_url") or f"https://github.com/{owner}/{repo}/actions/runs/{run_id}"
                    ok, where = download_run_logs(owner, repo, run_id, token, logs_dir)
                    if ok:
                        writer.writerow({"repository": f"{owner}/{repo}", "run_link": url})
                        saved_for_repo += 1
                    time.sleep(args.sleep)

                if saved_for_repo >= args.max_per_repo:
                    info(f"  Reached --max-per-repo={args.max_per_repo} for {owner}/{repo}.")
                    break

            info(f"  Saved logs for {saved_for_repo} failed runs.")
            # Light pause between repos
            time.sleep(args.sleep)

    info(f"Done. CSV written to: {csv_path}")
    info(f"Logs stored under:   {args.out}/<owner>__<repo>/logs/<run_id>.zip")


if __name__ == "__main__":
    main()
