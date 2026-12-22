"""The report on pull requests and on the local records."""
import argparse
import datetime as dt
import json
import re
from typing import List, Optional

from .base import EVENTS, EVENTS_OLD, ROOT
from .runlog import read_jsonl
from .pull_request import gh


# ---------------------------------------------------------------- factory report
def wilson(k: int, n: int) -> Optional[list]:
    """95% Wilson interval of k out of n, as two fractions."""
    if not n:
        return None
    z, p = 1.96, k / n
    mid, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
    return [round(max(0.0, mid - half), 2), round(min(1.0, mid + half), 2)]


def gh_time(s: Optional[str]) -> Optional[dt.datetime]:
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00")) if s else None
    except ValueError:
        return None


def factory_reverted_numbers(raw: List[dict], merged: List[dict]) -> set:
    """Return PR numbers from `merged` referenced by a later PR whose title starts with 'revert'."""
    numbers = {p["number"] for p in merged}
    return {n for p in raw if re.match(r"\s*revert\b", p.get("title") or "", re.I)
            for n in numbers if re.search(rf"#{n}\b", (p.get("title") or "") + " " + (p.get("body") or ""))}


def factory_pr_metrics(raw: List[dict], mine: List[dict]) -> dict:
    """Compute merge rate, timing, cost, review risk and revert counts for filtered agent PRs."""
    from collections import Counter
    merged = [p for p in mine if p.get("state") == "MERGED"]
    closed = [p for p in mine if p.get("state") == "CLOSED"]
    hours = sorted((gh_time(p["mergedAt"]) - gh_time(p["createdAt"])).total_seconds() / 3600
                   for p in merged if gh_time(p.get("mergedAt")) and gh_time(p["createdAt"]))
    costs = {p["number"]: float(m.group(1)) for p in mine for m in [re.search(r"Cost: \$([0-9]+(?:\.[0-9]+)?)", p.get("body") or "")] if m}
    risks = Counter(m.group(1) for p in mine for m in [re.search(r"Review risk: (HIGH|MEDIUM|LOW)", p.get("body") or "")] if m)
    reverted = factory_reverted_numbers(raw, merged)
    decided = len(merged) + len(closed)
    return {
        "pull_requests": len(mine), "merged": len(merged), "closed_without_merge": len(closed),
        "open": len(mine) - decided, "open_drafts": sum(1 for p in mine if p.get("state") == "OPEN" and p.get("isDraft")),
        "merge_rate": round(len(merged) / decided, 2) if decided else None, "merge_rate_ci95": wilson(len(merged), decided),
        "median_hours_to_merge": round(hours[len(hours) // 2], 1) if hours else None,
        "cost_usd": round(sum(costs.values()), 2) if costs else None, "with_cost": len(costs),
        "cost_per_merged_usd": round(sum(costs.values()) / len(merged), 2) if costs and merged and len(costs) == len(mine) else None,
        "review_risk": dict(risks), "reverted": len(reverted),
        "revert_rate": round(len(reverted) / len(merged), 2) if merged else None,
    }


def factory_github(a: argparse.Namespace):
    """The pull requests on branches with the agent prefix, from GitHub. None when the GitHub CLI does not answer."""
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=a.days)
    try:
        raw = json.loads(gh("pr", "list", "--state", "all", "--limit", "1000", "--json",
                            "number,title,headRefName,state,isDraft,createdAt,mergedAt,closedAt,body") or "[]")
    except (SystemExit, ValueError):
        return None
    mine = [p for p in raw if str(p.get("headRefName", "")).startswith(a.branch_prefix)
            and (gh_time(p.get("createdAt")) or since) >= since]
    return factory_pr_metrics(raw, mine)


def factory_local(days: int) -> dict:
    """What the run log of this machine has: pull requests refused for a red gate, unattended runs, triage results."""
    from collections import Counter
    cut = (dt.datetime.now() - dt.timedelta(days=days)).isoformat(timespec="seconds")
    evs = [e for p in (EVENTS_OLD, EVENTS) for e in read_jsonl(p) if str(e.get("ts", "")) >= cut]
    prs = Counter(e.get("result", "?") for e in evs if e.get("ev") == "pr")
    runs = Counter(e.get("result", "?") for e in evs if e.get("ev") == "gated-run")
    tri = Counter(e.get("result", "?") for e in evs if e.get("ev") == "triage")
    tried = prs["opened"] + prs["refused-red-gate"]
    return {
        "pr_opened": prs["opened"], "pr_refused_red_gate": prs["refused-red-gate"], "pr_refused_duplicate": prs["refused-duplicate"],
        "false_done_rate": round(prs["refused-red-gate"] / tried, 2) if tried else None,
        "false_done_ci95": wilson(prs["refused-red-gate"], tried),
        "gated_runs_pass": runs["pass"], "gated_runs_fail": runs["fail"],
        "triage_ready": tri["ready"], "triage_needs_info": tri["needs-info"],
    }


def print_factory_github(g: dict, rate) -> None:
    print(f"pull requests: {g['pull_requests']} opened · {g['merged']} merged · {g['closed_without_merge']} closed without merge · "
          f"{g['open']} open ({g['open_drafts']} drafts)")
    print(f"merge rate (of the decided ones): {rate(g['merge_rate'], g['merge_rate_ci95'])}")
    print("time to merge: " + (f"median {g['median_hours_to_merge']} hours" if g["median_hours_to_merge"] is not None else "no data"))
    if g["cost_usd"] is None:
        print("cost: not recorded in the pull requests (`memory.py pr --cost-usd`)")
    elif g["cost_per_merged_usd"] is not None:
        print(f"cost: ${g['cost_usd']:.2f} for all runs · ${g['cost_per_merged_usd']:.2f} for each merged pull request")
    else:
        print(f"cost: ${g['cost_usd']:.2f} in {g['with_cost']} of {g['pull_requests']} pull requests "
              "(not enough for a cost for each merged pull request)")
    if g["review_risk"]:
        print("review risk: " + " · ".join(f"{k} {v}" for k, v in sorted(g["review_risk"].items())))
    print(f"stability: {g['reverted']} of {g['merged']} merged pull requests were reverted" if g["merged"] else "stability: no merged pull request")


def cmd_factory(a: argparse.Namespace) -> None:
    """Numbers of the agent line: what came out, what was merged, how fast, at what cost, and what was reverted.

    Two sources. GitHub (durable): the pull requests on branches with the agent prefix. The local run log
    (this machine only, and a CI runner loses it): pull requests refused for a red gate, triage results.
    """
    data: dict = {"days": a.days, "branch_prefix": a.branch_prefix}
    if not a.no_github:
        data["github"] = factory_github(a)
    if ROOT.exists():
        data["local"] = factory_local(a.days)
    if a.json:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return

    def rate(x, ci):
        return "no data" if x is None else f"{x:.0%}" + (f" (95% interval {ci[0]:.0%} to {ci[1]:.0%})" if ci else "")
    print(f"# Factory report: last {a.days} days, branches `{a.branch_prefix}*`")
    g = data.get("github")
    if a.no_github:
        pass
    elif g is None:
        print("GitHub: not available (the GitHub CLI did not answer). The numbers below are from this machine only.")
    else:
        print_factory_github(g, rate)
    loc = data.get("local")
    if loc:
        print(f"this machine: {loc['pr_opened']} pull requests opened · {loc['pr_refused_red_gate']} refused for a red gate · "
              f"{loc['pr_refused_duplicate']} refused as duplicates")
        print(f"work that ended with a red gate (false \"done\"): {rate(loc['false_done_rate'], loc['false_done_ci95'])}")
        print(f"unattended runs: {loc['gated_runs_pass']} ended green · {loc['gated_runs_fail']} ended red · "
              f"triage: {loc['triage_ready']} ready · {loc['triage_needs_info']} sent back with questions")
