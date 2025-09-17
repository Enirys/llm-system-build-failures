# get_runs_counts_v2.py
import argparse, csv, os, re, sys, time, requests
from typing import Tuple, List, Dict, Any

GITHUB_API = "https://api.github.com"

def parse_args():
    ap = argparse.ArgumentParser(description="Count GitHub Actions workflow runs per repository (robust).")
    ap.add_argument("--projects", "-p", required=True, help="Path to file with repos: either full URLs or owner/repo, NO HEADER, one per line.")
    ap.add_argument("--token", "-t", default=os.getenv("GITHUB_TOKEN"), help="GitHub token (or set env GITHUB_TOKEN).")
    ap.add_argument("--out", "-o", default="runs_counts.csv", help="Output CSV path for counts.")
    ap.add_argument("--per-workflow", action="store_true", help="Also check runs per workflow (robust).")
    ap.add_argument("--timeout", type=int, default=25, help="HTTP timeout seconds.")
    ap.add_argument("--sleep", type=float, default=0.25, help="Sleep between API calls.")
    ap.add_argument("--max-workflows", type=int, default=500, help="Pagination cap for workflows.")
    return ap.parse_args()

def info(m): sys.stderr.write(f"[INFO] {m}\n"); sys.stderr.flush()
def warn(m): sys.stderr.write(f"[WARN] {m}\n"); sys.stderr.flush()

def parse_repo(line:str)->Tuple[str,str]:
    s=line.strip()
    m=re.match(r"^https?://(www\.)?github\.com/([^/]+)/([^/]+)/?$", s)
    if m: return m.group(2), m.group(3)
    m=re.match(r"^([^/]+)/([^/]+)$", s)
    if m: return m.group(1), m.group(2)
    raise ValueError(f"Not a GitHub repo: {line!r}")

def gh_get(path:str, token:str, timeout:int, params:Dict[str,Any]=None)->requests.Response:
    headers={"Accept":"application/vnd.github+json"}
    if token: headers["Authorization"]=f"Bearer {token}"
    return requests.get(f"{GITHUB_API}{path}", headers=headers, timeout=timeout, params=params)

def maybe_sleep_rate(resp:requests.Response, extra:float=0.0):
    try:
        remaining=int(resp.headers.get("X-RateLimit-Remaining","1"))
        reset=int(resp.headers.get("X-RateLimit-Reset","0"))
    except ValueError:
        remaining=1; reset=0
    if remaining<=1 and reset>0:
        sleep_s=max(0, reset-int(time.time())+5)
        warn(f"Rate limit near exhausted; sleeping {sleep_s}s…")
        time.sleep(sleep_s+extra)

def get_repo_runs_total(owner, repo, token, timeout)->Tuple[int,str]:
    r=gh_get(f"/repos/{owner}/{repo}/actions/runs", token, timeout, params={"per_page":1})
    note=f"repo_runs_http_{r.status_code}"
    if r.status_code==200:
        j=r.json()
        total=int(j.get("total_count",0))
        note="repo_runs_ok"
        maybe_sleep_rate(r)
        return total, note
    maybe_sleep_rate(r)
    return 0, note

def list_workflows_paginated(owner, repo, token, timeout, max_items=500)->Tuple[List[Dict[str,Any]],str]:
    workflows=[]; page=1; note="workflows_http_?"
    while True:
        r=gh_get(f"/repos/{owner}/{repo}/actions/workflows", token, timeout, params={"per_page":100,"page":page})
        note=f"workflows_http_{r.status_code}"
        if r.status_code!=200:
            maybe_sleep_rate(r); break
        j=r.json()
        batch=j.get("workflows") or []
        workflows.extend(batch)
        maybe_sleep_rate(r)
        if len(batch)<100 or len(workflows)>=max_items:
            note="workflows_ok"
            break
        page+=1
    return workflows[:max_items], note

def get_workflow_runs_total(owner, repo, workflow_id, token, timeout)->Tuple[int,str]:
    r=gh_get(f"/repos/{owner}/{repo}/actions/workflows/{workflow_id}/runs", token, timeout, params={"per_page":1})
    note=f"wf_runs_http_{r.status_code}"
    if r.status_code==200:
        j=r.json()
        total=int(j.get("total_count",0))
        note="wf_runs_ok"
        maybe_sleep_rate(r)
        return total, note
    maybe_sleep_rate(r)
    return 0, note

def main():
    a=parse_args()
    if not a.token:
        warn("No token provided; you will be heavily rate-limited.")

    with open(a.projects,"r",encoding="utf-8") as f:
        lines=[ln.strip() for ln in f if ln.strip()]

    rows=[]
    for i,line in enumerate(lines,1):
        try:
            owner, repo = parse_repo(line)
        except ValueError as e:
            warn(str(e))
            rows.append({"repo":line,"owner":"","name":"","runs_repo":0,"workflows":0,"runs_sum_wf":"","note":"invalid_input"})
            continue

        if i%20==0: info(f"Processed {i}/{len(lines)}…")

        runs_repo, note_repo = get_repo_runs_total(owner, repo, a.token, a.timeout)

        workflows, note_wf = list_workflows_paginated(owner, repo, a.token, a.timeout, a.max_workflows)
        wf_count=len(workflows)

        runs_sum_wf=""; wf_any=False; extra=""
        if a.per_workflow:
            total=0
            for wf in workflows:
                wf_id=wf.get("id")
                if wf_id is None: continue
                wf_runs, _ = get_workflow_runs_total(owner, repo, wf_id, a.token, a.timeout)
                total += wf_runs
                if wf_runs>0: wf_any=True
                time.sleep(a.sleep)
            runs_sum_wf = total
            if runs_repo==0 and wf_any:
                extra=";wf_runs_any>0"

        rows.append({
            "repo": f"https://github.com/{owner}/{repo}",
            "owner": owner,
            "name": repo,
            "runs_repo": runs_repo,
            "workflows": wf_count,
            "runs_sum_wf": runs_sum_wf,
            "note": f"{note_repo};{note_wf}{extra}"
        })

        time.sleep(a.sleep)

    rows.sort(key=lambda r: r["runs_repo"], reverse=True)
    with open(a.out,"w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f, fieldnames=["repo","owner","name","runs_repo","workflows","runs_sum_wf","note"])
        w.writeheader(); w.writerows(rows)
    print(f"Wrote {len(rows)} rows to {a.out}")

if __name__=="__main__":
    main()
