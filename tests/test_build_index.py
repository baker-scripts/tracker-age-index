import json
import os
import subprocess
from pathlib import Path

import pytest

import build_index as bi

YML = """---
id: {id}
name: {name}
type: private
links:
  - https://www.{domain}/
legacylinks:
  - https://old.{domain2}/
caps:
  categorymappings:
    - {{id: 1, cat: Movies, desc: "x"}}
"""

CS = """public class BeyondHD : IndexerBase {
    public override string SiteLink { get; protected set; } = "https://beyond-hd.me/";
    public override string[] LegacySiteLinks { get; protected set; } = new[] {
        "https://old.beyondhd.example/",
    };
}
"""


def commit(repo: Path, date: str, msg: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_DATE": f"{date}T12:00:00Z",
        "GIT_COMMITTER_DATE": f"{date}T12:00:00Z",
    }
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", msg],
        check=True,
        env=env,
    )


def make_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "-C", str(path), "init", "-q", "-b", "main"], check=True)
    return path


def write(repo: Path, rel: str, text: str) -> None:
    f = repo / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def yml(**kw) -> str:
    return YML.format(**kw)


@pytest.fixture
def repos(tmp_path):
    j = make_repo(tmp_path / "jackett")
    defs = "src/Jackett.Common/Definitions"
    write(j, "src/Jackett.Common/Indexers/BeyondHD.cs", CS)
    commit(j, "2016-03-01", "add cs")
    write(j, f"{defs}/alpha.yml", yml(id="alpha", name="Alpha", domain="alpha.org", domain2="alpha.net"))
    commit(j, "2019-05-05", "add alpha")
    subprocess.run(["git", "-C", str(j), "rm", "-q", "src/Jackett.Common/Indexers/BeyondHD.cs"], check=True)
    write(j, f"{defs}/beyond-hd.yml", yml(id="beyond-hd", name="BeyondHD", domain="beyond-hd.me", domain2="x.example"))
    commit(j, "2021-02-02", "convert to yml")
    renamed = (j / defs / "alpha.yml").read_text().replace("id: alpha", "id: alpha-renamed")
    subprocess.run(["git", "-C", str(j), "rm", "-q", f"{defs}/alpha.yml"], check=True)
    write(j, f"{defs}/alpha-renamed.yml", renamed)
    commit(j, "2024-04-04", "rename alpha")
    write(j, f"{defs}/newbie.yml", yml(id="newbie", name="Newbie", domain="newbie.cc", domain2="newbie.net"))
    commit(j, "2026-11-30", "add newbie")
    write(j, "src/Jackett.Common/Indexers/Definitions/Abstract/Base.cs", "class Base {}")
    commit(j, "2026-12-01", "abstract base")

    p = make_repo(tmp_path / "prowlarr")
    write(p, "definitions/v3/gamma.yml", yml(id="gamma", name="Gamma", domain="gamma.io", domain2="gamma.net"))
    commit(p, "2022-07-01", "add gamma v3")
    write(p, "definitions/v11/gamma.yml", (p / "definitions/v3/gamma.yml").read_text())
    write(p, "definitions/v11/newbie.yml", yml(id="newbie", name="Newbie", domain="newbie.cc", domain2="newbie.net"))
    commit(p, "2026-12-02", "bump v11")
    return tmp_path


def test_registrable():
    assert bi.registrable("www.example.org") == "example.org"
    assert bi.registrable("tracker.foo.co.uk") == "foo.co.uk"
    assert bi.registrable("example.org:8080") == "example.org"
    assert bi.registrable("10.0.0.1") == "10.0.0.1"


@pytest.mark.parametrize(
    "suffix",
    ["net.br", "org.pl", "edu.cn", "kiev.ua", "hopto.org", "bounceme.net", "us.kg", "myds.me", "spdns.eu"],
)
def test_registrable_keeps_site_label_on_shared_suffix(suffix):
    assert bi.registrable(f"www.tracker.{suffix}") == f"tracker.{suffix}"


@pytest.mark.parametrize(
    ("host", "domain"),
    [("www.example.pl", "example.pl"), ("www.kiev.com", "kiev.com"), ("www.tracker.edu.cn.net", "cn.net")],
)
def test_registrable_leaves_ordinary_domains(host, domain):
    assert bi.registrable(host) == domain


def test_norm_key():
    assert bi.norm_key("Beyond-HD") == bi.norm_key("BeyondHD") == "beyondhd"


def test_parse_yml_collects_links_and_legacy():
    rec = bi.parse_yml(yml(id="a", name="A B", domain="a.org", domain2="z.net"))
    assert rec == {"id": "a", "name": "A B", "domains": {"a.org", "z.net"}}


def test_parse_yml_ignores_urls_outside_links():
    text = "id: a\nname: A\nlinks:\n  - https://a.org/\nsettings:\n  - name: x\n    default: https://other.example/\n"
    assert bi.parse_yml(text)["domains"] == {"a.org"}


def test_parse_cs_reads_sitelink_and_legacy():
    rec = bi.parse_cs(CS, "BeyondHD")
    assert rec["has_link"]
    assert rec["domains"] == {"beyond-hd.me", "beyondhd.example"}


def test_parse_log_rename_inherits_oldest_date():
    log = "@@2020-01-01\nA\tfoo.yml\n@@2022-02-02\nR100\tfoo.yml\tbar.yml\n@@2023-01-01\nA\tbaz.yml\n"
    assert bi.parse_log(log) == {"foo.yml": "2020-01-01", "bar.yml": "2020-01-01", "baz.yml": "2023-01-01"}


def test_build_merges_cs_history_into_yml_and_follows_renames(repos):
    index = bi.build(repos / "jackett", repos / "prowlarr", "2026-12-08")
    by_id = {t["id"]: t for t in index["trackers"]}
    assert by_id["beyond-hd"]["first_added"] == "2016-03-01"
    assert by_id["beyond-hd"]["domains"] == ["beyond-hd.me", "x.example"]
    assert by_id["alpha-renamed"]["first_added"] == "2019-05-05"
    assert by_id["newbie"]["first_added"] == "2026-11-30"
    assert by_id["newbie"]["source"] == "jackett"
    assert by_id["gamma"]["first_added"] == "2022-07-01"
    assert by_id["gamma"]["source"] == "prowlarr"
    assert "Base" not in by_id
    assert index["version"] == 1
    assert index["generated"] == "2026-12-08"


def test_cli_build_writes_json(repos, tmp_path):
    out = tmp_path / "out.json"
    subprocess.run(
        [
            "python3",
            bi.__file__,
            "build",
            "--jackett",
            str(repos / "jackett"),
            "--prowlarr",
            str(repos / "prowlarr"),
            "--out",
            str(out),
        ],
        check=True,
    )
    assert json.loads(out.read_text())["trackers"]


@pytest.mark.parametrize("host", ["kinozal-tv.appspot.com", "1337x.ninjaproxy1.com", "rutor.root.yt"])
def test_registrable_keeps_site_label_on_shared_proxy_hosts(host):
    assert bi.registrable(host) == host


def test_registrable_leaves_two_trackers_of_one_owner_on_their_domain():
    assert bi.registrable("u2.dmhy.org") == bi.registrable("share.dmhy.org") == "dmhy.org"
