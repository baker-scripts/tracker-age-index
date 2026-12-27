#!/usr/bin/env python3
"""Build index.json: the earliest date each tracker was added to Jackett or Prowlarr.

Reads full git clones of Jackett/Jackett and Prowlarr/Indexers. One `git log`
pass per repo finds each definition file's first add, following renames.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

JACKETT_URL = "https://github.com/Jackett/Jackett.git"
PROWLARR_URL = "https://github.com/Prowlarr/Indexers.git"
DATA_URL = "git@github.com:baker-scripts/tracker-age-index.git"

JACKETT_HISTORY_PATHS = [
    "src/Jackett.Common/Definitions/*.yml",
    "src/Jackett/Definitions/*.yml",
    "src/Jackett.Common/Indexers/Definitions/*.cs",
    "src/Jackett.Common/Indexers/*.cs",
    "src/Jackett/Indexers/*.cs",
]
JACKETT_YML_GLOB = "src/Jackett.Common/Definitions/*.yml"
JACKETT_CS_GLOB = "src/Jackett.Common/Indexers/Definitions/*.cs"
PROWLARR_PATHS = ["definitions/v*/*.yml"]

# Second-level labels under which the registrable domain has three labels.
MULTI_PART_SUFFIXES = frozenset(
    [
        "co.uk", "org.uk", "ac.uk", "me.uk", "com.au", "net.au", "org.au", "co.nz", "co.jp", "ne.jp",
        "or.jp", "com.br", "com.mx", "com.ar", "com.tr", "co.za", "co.in", "co.il", "com.cn", "com.hk",
        "com.sg", "com.tw", "net.br", "org.pl", "edu.cn", "kiev.ua",
        "hopto.org", "bounceme.net", "us.kg", "myds.me", "spdns.eu", "appspot.com",
        # Proxy hosts that give each tracker its own subdomain.
        "abcproxy.org", "ind-unblock.xyz", "mrunblock.bond", "ninjaproxy1.com", "nocensor.cloud",
        "proxyninja.net", "proxyninja.org", "proxyportal.fun", "proxyportal.pw", "root.yt",
        "torrentbay.st", "torrentsbay.org", "uk-unblock.pro", "uk-unblock.xyz", "unblocked.bar",
        "unblocked.monster", "unblocked.rest", "unblockit.download", "unblockninja.com",
    ]
)  # fmt: skip
URL_RE = re.compile(r"https?://[^\s'\",\]\)>]+")


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def registrable(host: str) -> str:
    host = host.lower().strip(".").split(":")[0]
    if re.fullmatch(r"[\d.]+", host):
        return host
    labels = host.split(".")
    if len(labels) <= 2:
        return host
    if ".".join(labels[-2:]) in MULTI_PART_SUFFIXES:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def domains_in(text: str) -> set[str]:
    out = set()
    for url in URL_RE.findall(text):
        host = urlparse(url).hostname
        if host:
            out.add(registrable(host))
    return out


def parse_yml(text: str) -> dict:
    """Top-level id, name, and link domains of a Cardigann definition."""
    ident = name = None
    link_text: list[str] = []
    in_links = False
    for line in text.splitlines():
        if line and not line[0].isspace() and not line.startswith("-"):
            in_links = False
            m = re.match(r"(id|name|links|legacylinks):\s*(.*)$", line)
            if not m:
                continue
            key, val = m.group(1), m.group(2).strip().strip("'\"")
            if key == "id":
                ident = val
            elif key == "name":
                name = val
            else:
                in_links = True
                link_text.append(val)
        elif in_links:
            link_text.append(line)
    return {"id": ident, "name": name, "domains": domains_in("\n".join(link_text))}


def parse_cs(text: str, stem: str) -> dict:
    chunks = re.findall(r"(?:SiteLink|LegacySiteLinks)\b[^=]*?\}\s*=\s*(.*?);", text, flags=re.DOTALL)
    return {"id": stem, "name": stem, "domains": domains_in("\n".join(chunks)), "has_link": bool(chunks)}


def parse_log(text: str) -> dict[str, str]:
    """Map path -> earliest add date from `git log --reverse --name-status --format=@@%as`."""
    dates: dict[str, str] = {}
    date = ""
    for line in text.splitlines():
        if line.startswith("@@"):
            date = line[2:]
        elif line:
            parts = line.split("\t")
            if parts[0] == "A":
                dates[parts[1]] = min(dates.get(parts[1], date), date)
            elif parts[0].startswith("R"):
                old, new = parts[1], parts[2]
                dates[new] = min(dates.get(old, date), dates.get(new, date))
    return dates


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    res = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env={**os.environ, **(env or {})},
    )
    return res.stdout


def add_dates(repo: Path, paths: list[str]) -> dict[str, str]:
    out = git(
        repo,
        "-c", "diff.renameLimit=20000",
        "log", "--reverse", "--diff-filter=AR", "-M90%", "--name-status", "--format=@@%as",
        "--", *paths,
    )  # fmt: skip
    return parse_log(out)


def head_files(repo: Path, glob: str) -> list[str]:
    return [p for p in git(repo, "ls-files", "--", glob).splitlines() if p]


def collect(repo: Path, source: str, history_paths: list[str], globs: list[tuple[str, str]]) -> list[dict]:
    earliest: dict[str, str] = {}
    for path, date in add_dates(repo, history_paths).items():
        key = norm_key(Path(path).stem)
        earliest[key] = min(earliest.get(key, date), date)
    rows = []
    for glob, kind in globs:
        for path in head_files(repo, glob):
            text = (repo / path).read_text(encoding="utf-8", errors="replace")
            stem = Path(path).stem
            rec = parse_yml(text) if kind == "yml" else parse_cs(text, stem)
            if kind == "cs" and not rec.pop("has_link"):
                continue
            rec["id"] = rec["id"] or stem
            rec["name"] = rec["name"] or rec["id"]
            found = [earliest[k] for k in {norm_key(rec["id"]), norm_key(stem)} if k in earliest]
            rec["first_added"] = min(found) if found else None
            rec["source"] = source
            rows.append(rec)
    return rows


def merge(rows: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for rec in rows:
        key = norm_key(rec["id"])
        cur = merged.get(key)
        if cur is None:
            merged[key] = {**rec, "domains": set(rec["domains"])}
            continue
        cur["domains"] |= rec["domains"]
        if rec["first_added"] and (not cur["first_added"] or rec["first_added"] < cur["first_added"]):
            cur["first_added"], cur["source"] = rec["first_added"], rec["source"]
    out = []
    for cur in merged.values():
        if cur["first_added"]:
            cur["domains"] = sorted(cur["domains"])
            out.append(cur)
    return sorted(out, key=lambda r: r["id"].lower())


def build(jackett: Path, prowlarr: Path, today: str) -> dict:
    rows = collect(jackett, "jackett", JACKETT_HISTORY_PATHS, [(JACKETT_YML_GLOB, "yml"), (JACKETT_CS_GLOB, "cs")])
    rows += collect(prowlarr, "prowlarr", PROWLARR_PATHS, [("definitions/v*/*.yml", "yml")])
    return {
        "version": 1,
        "generated": today,
        "sources": {
            "jackett": git(jackett, "rev-parse", "HEAD").strip(),
            "prowlarr": git(prowlarr, "rev-parse", "HEAD").strip(),
        },
        "trackers": merge(rows),
    }


def sync_clone(url: str, path: Path) -> None:
    if (path / ".git").is_dir():
        subprocess.run(["git", "-C", str(path), "fetch", "--prune", "origin"], check=True)
        subprocess.run(["git", "-C", str(path), "reset", "--hard", "origin/HEAD"], check=True)
    else:
        subprocess.run(["git", "clone", "--quiet", url, str(path)], check=True)


def update(state: Path, data_url: str) -> None:
    state.mkdir(parents=True, exist_ok=True)
    jackett, prowlarr, data = state / "Jackett", state / "Indexers", state / "data"
    sync_clone(JACKETT_URL, jackett)
    sync_clone(PROWLARR_URL, prowlarr)
    sync_clone(data_url, data)
    today = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    index = build(jackett, prowlarr, today)
    if len(index["trackers"]) < 300:
        sys.exit(f"refusing to publish: only {len(index['trackers'])} trackers")
    (data / "index.json").write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    ident = ["-c", "user.name=github-actions[bot]", "-c", "user.email=actions@bakerflix.app"]
    git(data, "add", "index.json")
    if not git(data, "status", "--porcelain").strip():
        print("index unchanged")
        return
    git(data, *ident, "commit", "-q", "-m", f"data: index {today} ({len(index['trackers'])} trackers)")
    git(data, "push", "origin", "HEAD")
    print(f"published {len(index['trackers'])} trackers for {today}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="build index.json from two existing clones")
    b.add_argument("--jackett", type=Path, required=True)
    b.add_argument("--prowlarr", type=Path, required=True)
    b.add_argument("--out", type=Path, default=Path("index.json"))
    u = sub.add_parser("update", help="fetch clones, build, commit and push index.json")
    u.add_argument("--state", type=Path, required=True)
    u.add_argument("--data-url", default=DATA_URL)
    args = ap.parse_args()
    if args.cmd == "build":
        today = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
        index = build(args.jackett, args.prowlarr, today)
        args.out.write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {len(index['trackers'])} trackers to {args.out}")
    else:
        update(args.state, args.data_url)


if __name__ == "__main__":
    main()
