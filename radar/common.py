import hashlib
import json
import os
import re
import sqlite3
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DATA.mkdir(exist_ok=True)
UA = "paper-radar/0.1 (personal research digest)"


def config() -> dict:
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def http(url, data=None, retries=5, timeout=60) -> bytes:
    body = json.dumps(data).encode() if data is not None else None
    headers = {"User-Agent": UA}
    if "semanticscholar.org" in url and os.environ.get("S2_API_KEY"):
        headers["x-api-key"] = os.environ["S2_API_KEY"]
    if body:
        headers["Content-Type"] = "application/json"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2 ** attempt * 3)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            if attempt < retries - 1:
                time.sleep(2 ** attempt * 3)
                continue
            raise


def http_json(url, data=None, **kw):
    return json.loads(http(url, data, **kw))


def norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())


def safe_id(s: str) -> str:
    """A db-segment-safe id (letters, digits, _ - . ~ : @ +)."""
    s = re.sub(r"[^A-Za-z0-9_\-.~:@+]", "_", s)
    return s if len(s) <= 120 else hashlib.sha1(s.encode()).hexdigest()[:20]


def db() -> sqlite3.Connection:
    con = sqlite3.connect(DATA / "radar.sqlite")
    con.row_factory = sqlite3.Row
    con.executescript("""
    create table if not exists items(
      id text primary key, kind text, source text, title text, abstract text,
      authors text, url text, published text, arxiv_id text, tkey text,
      first_seen text, status text, prefilter real);
    create index if not exists items_tkey on items(tkey);
    create index if not exists items_seen on items(first_seen);
    create table if not exists judgments(
      item_id text primary key, run_date text, verdict text, score real,
      tags text, why text, evidence text, scale text, model text, criteria text);
    create table if not exists author_info(
      item_id text primary key, authors text, fetched_at text);
    create table if not exists authors(
      s2_id text primary key, name text, hindex int, papers int,
      citations int, affiliations text, fetched_at text);
    create table if not exists inst_info(
      item_id text primary key, data text, source text, fetched_at text);
    create table if not exists state(key text primary key, value text);
    """)
    return con


def get_state(con, key, default=None):
    r = con.execute("select value from state where key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def set_state(con, key, value):
    con.execute("insert or replace into state values(?,?)", (key, json.dumps(value)))
    con.commit()
