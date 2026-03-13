#!/usr/bin/env python3
"""
git-audit — summarize repo activity from the command line.

Usage:
    git-audit <repo_path> [options]

Options:
    --since DAYS        Limit to last N days (default: 90)
    --author AUTHOR     Filter by author name or email substring
    --top N             Show top N files/authors (default: 10)
    --json              Output raw JSON instead of a table
    --branch BRANCH     Analyze a specific branch (default: current)
    -h, --help          Show this help message
"""

import argparse
import json
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path


# ── ANSI colours (disabled automatically when piped) ─────────────────────────

def _supports_color():
    return sys.stdout.isatty()

BOLD   = "\033[1m"   if _supports_color() else ""
DIM    = "\033[2m"   if _supports_color() else ""
CYAN   = "\033[36m"  if _supports_color() else ""
GREEN  = "\033[32m"  if _supports_color() else ""
YELLOW = "\033[33m"  if _supports_color() else ""
RED    = "\033[31m"  if _supports_color() else ""
RESET  = "\033[0m"   if _supports_color() else ""


# ── Git helpers ───────────────────────────────────────────────────────────────

def run_git(args, cwd):
    """Run a git command and return stdout lines. Raises on error."""
    result = subprocess.run(
        ["git"] + args,
        cwd=cwd,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    return result.stdout.strip()


def get_repo_root(path):
    try:
        return run_git(["rev-parse", "--show-toplevel"], cwd=path)
    except RuntimeError:
        raise SystemExit(f"{RED}Error:{RESET} '{path}' is not inside a git repository.")


def get_current_branch(repo):
    try:
        return run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo)
    except RuntimeError:
        return "HEAD"


def get_all_branches(repo):
    """Return list of (name, last_commit_date) for all local branches."""
    out = run_git(
        ["for-each-ref", "--format=%(refname:short) %(committerdate:iso8601)", "refs/heads/"],
        cwd=repo,
    )
    branches = []
    for line in out.splitlines():
        parts = line.strip().split(" ", 1)
        if len(parts) == 2:
            name, date_str = parts
            try:
                dt = datetime.fromisoformat(date_str.strip())
                branches.append((name, dt))
            except ValueError:
                pass
    return branches


# ── Commit parsing ────────────────────────────────────────────────────────────

SEPARATOR = "---COMMIT---"
LOG_FORMAT = f"{SEPARATOR}%n%H%n%an%n%ae%n%aI%n%s%n%P"

def parse_commits(repo, since_days, author_filter, branch):
    """Fetch and parse commits into a list of dicts."""
    since_date = (datetime.now(timezone.utc) - timedelta(days=since_days)).strftime("%Y-%m-%d")

    args = [
        "log", branch,
        f"--since={since_date}",
        f"--format={LOG_FORMAT}",
        "--name-only",         # append list of changed files after each commit
    ]
    if author_filter:
        args += [f"--author={author_filter}"]

    raw = run_git(args, cwd=repo)
    if not raw:
        return []

    blocks = raw.split(SEPARATOR)
    commits = []

    for block in blocks:
        lines = block.strip().splitlines()
        if len(lines) < 5:
            continue
        sha, author_name, author_email, date_str, subject = lines[:5]
        parents_line = lines[5] if len(lines) > 5 else ""
        changed_files = [l.strip() for l in lines[6:] if l.strip()]

        try:
            date = datetime.fromisoformat(date_str)
        except ValueError:
            continue

        commits.append({
            "sha": sha[:8],
            "author_name": author_name,
            "author_email": author_email,
            "date": date,
            "subject": subject,
            "is_merge": bool(parents_line.strip().count(" ") >= 1),
            "files": changed_files,
        })

    return commits


# ── Analyzers ─────────────────────────────────────────────────────────────────

def analyze_authors(commits):
    """Per-author commit count and file-change count."""
    authors = defaultdict(lambda: {"commits": 0, "files_changed": 0, "email": ""})
    for c in commits:
        name = c["author_name"]
        authors[name]["commits"] += 1
        authors[name]["files_changed"] += len(c["files"])
        authors[name]["email"] = c["author_email"]
    return dict(authors)


def analyze_file_churn(commits):
    """How many times each file was touched."""
    churn = defaultdict(int)
    for c in commits:
        for f in c["files"]:
            churn[f] += 1
    return dict(churn)


def analyze_activity_by_weekday(commits):
    """Commit count per day of week (0=Mon … 6=Sun)."""
    days = defaultdict(int)
    for c in commits:
        days[c["date"].weekday()] += 1
    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    return {day_names[i]: days[i] for i in range(7)}


def analyze_stale_branches(repo, since_days):
    """Return branches with no commit in since_days days."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=since_days)
    stale = []
    for name, last_date in get_all_branches(repo):
        # Make offset-aware if needed
        if last_date.tzinfo is None:
            last_date = last_date.replace(tzinfo=timezone.utc)
        if last_date < cutoff:
            age_days = (datetime.now(timezone.utc) - last_date).days
            stale.append({"branch": name, "last_commit_days_ago": age_days})
    return sorted(stale, key=lambda x: x["last_commit_days_ago"], reverse=True)


def analyze_commit_velocity(commits, since_days):
    """Commits per week over the analysis window."""
    if not commits:
        return []
    now = datetime.now(timezone.utc)
    weeks = defaultdict(int)
    for c in commits:
        date = c["date"]
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        week_ago = (now - date).days // 7
        weeks[week_ago] += 1
    # Return ordered from oldest to newest week
    max_week = since_days // 7
    return [
        {"week_label": f"-{w}w", "commits": weeks.get(w, 0)}
        for w in range(max_week, -1, -1)
    ]


# ── Reporters ─────────────────────────────────────────────────────────────────

def _bar(value, max_value, width=20):
    if max_value == 0:
        return " " * width
    filled = round(value / max_value * width)
    return "█" * filled + "░" * (width - filled)


def print_header(text):
    print(f"\n{BOLD}{CYAN}{text}{RESET}")
    print(DIM + "─" * 60 + RESET)


def print_report(data, top_n):
    commits      = data["commits"]
    authors      = data["authors"]
    churn        = data["file_churn"]
    weekdays     = data["activity_by_weekday"]
    stale        = data["stale_branches"]
    velocity     = data["commit_velocity"]
    meta         = data["meta"]

    # ── Summary ──────────────────────────────────────────────────────────────
    print_header("repo summary")
    print(f"  {'Path':<18} {meta['repo_path']}")
    print(f"  {'Branch':<18} {meta['branch']}")
    print(f"  {'Period':<18} last {meta['since_days']} days")
    print(f"  {'Total commits':<18} {BOLD}{len(commits)}{RESET}")
    print(f"  {'Unique authors':<18} {BOLD}{len(authors)}{RESET}")
    merge_count = sum(1 for c in commits if c["is_merge"])
    print(f"  {'Merge commits':<18} {merge_count}")

    # ── Commit velocity ───────────────────────────────────────────────────────
    if velocity:
        print_header("commit velocity (most recent on right)")
        max_v = max(w["commits"] for w in velocity) or 1
        # Show last 12 weeks max for readability
        for w in velocity[-12:]:
            bar = _bar(w["commits"], max_v, width=24)
            label = w["week_label"].rjust(4)
            print(f"  {DIM}{label}{RESET}  {GREEN}{bar}{RESET}  {w['commits']}")

    # ── Top authors ───────────────────────────────────────────────────────────
    print_header(f"top {top_n} authors by commits")
    sorted_authors = sorted(authors.items(), key=lambda x: x[1]["commits"], reverse=True)[:top_n]
    max_commits = sorted_authors[0][1]["commits"] if sorted_authors else 1
    for name, stats in sorted_authors:
        bar = _bar(stats["commits"], max_commits, width=20)
        print(f"  {name:<22} {YELLOW}{bar}{RESET}  {stats['commits']} commits  "
              f"{DIM}({stats['files_changed']} files){RESET}")

    # ── Hottest files ─────────────────────────────────────────────────────────
    print_header(f"top {top_n} most-changed files (churn)")
    sorted_files = sorted(churn.items(), key=lambda x: x[1], reverse=True)[:top_n]
    max_churn = sorted_files[0][1] if sorted_files else 1
    for path, count in sorted_files:
        bar = _bar(count, max_churn, width=20)
        short = path if len(path) <= 40 else "…" + path[-39:]
        heat = RED if count >= max_churn * 0.7 else YELLOW if count >= max_churn * 0.3 else GREEN
        print(f"  {short:<42} {heat}{bar}{RESET}  {count}x")

    # ── Activity by weekday ───────────────────────────────────────────────────
    print_header("activity by day of week")
    max_day = max(weekdays.values()) or 1
    for day, count in weekdays.items():
        bar = _bar(count, max_day, width=20)
        print(f"  {day}  {CYAN}{bar}{RESET}  {count}")

    # ── Stale branches ────────────────────────────────────────────────────────
    print_header("stale branches (no commits in analysis window)")
    if stale:
        for b in stale[:top_n]:
            age = b["last_commit_days_ago"]
            color = RED if age > 180 else YELLOW
            print(f"  {color}{'●'}{RESET}  {b['branch']:<35} {DIM}{age} days ago{RESET}")
    else:
        print(f"  {GREEN}No stale branches found.{RESET}")

    print()


# ── Entry point ───────────────────────────────────────────────────────────────

def build_parser():
    p = argparse.ArgumentParser(
        prog="git-audit",
        description="Summarize git repo activity.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("repo", nargs="?", default=".", help="Path to git repo (default: .)")
    p.add_argument("--since", type=int, default=90, metavar="DAYS",
                   help="Analyze last N days (default: 90)")
    p.add_argument("--author", default=None, metavar="AUTHOR",
                   help="Filter by author name or email substring")
    p.add_argument("--top", type=int, default=10, metavar="N",
                   help="Show top N entries (default: 10)")
    p.add_argument("--json", action="store_true", help="Output raw JSON")
    p.add_argument("--branch", default=None, metavar="BRANCH",
                   help="Branch to analyze (default: current)")
    return p


def main():
    parser = build_parser()
    args = parser.parse_args()

    repo = get_repo_root(args.repo)
    branch = args.branch or get_current_branch(repo)

    print(f"{DIM}Analyzing {repo} on branch '{branch}'…{RESET}", file=sys.stderr)

    commits = parse_commits(repo, args.since, args.author, branch)

    if not commits:
        print(f"{YELLOW}No commits found for the given filters.{RESET}")
        sys.exit(0)

    data = {
        "meta": {
            "repo_path": repo,
            "branch": branch,
            "since_days": args.since,
            "author_filter": args.author,
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "commits": [
            {**c, "date": c["date"].isoformat()} for c in commits
        ],
        "authors": analyze_authors(commits),
        "file_churn": analyze_file_churn(commits),
        "activity_by_weekday": analyze_activity_by_weekday(commits),
        "stale_branches": analyze_stale_branches(repo, args.since),
        "commit_velocity": analyze_commit_velocity(commits, args.since),
    }

    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        # Restore datetime objects for display
        for c in commits:
            pass  # already have originals in commits list
        print_report(data, args.top)


if __name__ == "__main__":
    main()
