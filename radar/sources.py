"""Fetchers. Each yields normalized item dicts:
{id, kind, source, title, abstract, authors[list[str]], url, published, arxiv_id}
"""
import html
import json
import re
import time
from datetime import datetime, timedelta, timezone

import feedparser

from .common import DATA, http_json, log, safe_id

S2 = "https://api.semanticscholar.org/graph/v1"
ARXIV_ID = re.compile(r"(\d{4}\.\d{4,5})")


def _strip_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def arxiv_rss(categories, announce_types, tries=3):
    """The feed holds only the latest announcement (Mon-Fri mornings in Europe),
    so an empty weekday feed is a failed fetch, not a quiet day: retry, then raise."""
    url = "https://rss.arxiv.org/rss/" + "+".join(categories)
    for attempt in range(tries):
        feed = feedparser.parse(url, agent="paper-radar/0.1")
        ok = feed.get("status") == 200 and not (feed.bozo and not feed.entries)
        if ok and (feed.entries or datetime.now().weekday() >= 5):
            break
        log(f"arxiv rss: attempt {attempt + 1} got status={feed.get('status')} "
            f"entries={len(feed.entries)} {feed.get('bozo_exception', '')}")
        if attempt < tries - 1:
            time.sleep(60)
    else:
        raise RuntimeError("arXiv feed unreachable or empty on a weekday; today's batch would be lost")
    log(f"arxiv rss: {len(feed.entries)} entries")
    for e in feed.entries:
        if e.get("arxiv_announce_type") not in announce_types:
            continue
        m = ARXIV_ID.search(e.get("id", "") or e.link)
        if not m:
            continue
        aid = m.group(1)
        abstract = e.get("summary", "").split("Abstract:", 1)[-1].strip()
        names = []
        for a in e.get("authors", []):
            names += [n.strip() for n in a.get("name", "").split(",") if n.strip()]
        cats = [t["term"] for t in e.get("tags", [])]
        yield dict(id=aid, kind="paper", source="arXiv " + (cats[0] if cats else ""),
                   title=_strip_html(e.title), abstract=_strip_html(abstract),
                   authors=names, url=f"https://arxiv.org/abs/{aid}",
                   published=time.strftime("%Y-%m-%d", e.published_parsed) if e.get("published_parsed") else None,
                   arxiv_id=aid)


def resolve_seeds(titles):
    """Map seed titles to S2 paper ids, cached in data/seeds.json."""
    path = DATA / "seeds.json"
    seeds = json.loads(path.read_text()) if path.exists() else {}
    for t in titles:
        if t in seeds:
            continue
        try:
            fields = "fields=title,externalIds,authors,abstract"
            if t.lower().startswith("arxiv:"):
                p = http_json(f"{S2}/paper/ARXIV:{t[6:].strip()}?{fields}")
            else:
                p = http_json(f"{S2}/paper/search/match?query={_q(t)}&{fields}")["data"][0]
            seeds[t] = dict(s2=p["paperId"], title=p["title"], arxiv=p.get("externalIds", {}).get("ArXiv"),
                            authors=[(a.get("authorId"), a["name"]) for a in p.get("authors", [])],
                            abstract=p.get("abstract") or "")
            log(f"seed: {t[:50]!r} -> {p['title'][:60]!r}")
        except Exception as ex:
            log(f"seed not resolved: {t!r} ({ex})")
        time.sleep(1.2)
        path.write_text(json.dumps(seeds, indent=1, ensure_ascii=False))
    return {t: seeds[t] for t in titles if t in seeds}


def _q(s):
    import urllib.parse
    return urllib.parse.quote(s)


def s2_citations(seeds, known, baseline_days):
    """New papers citing the seeds. `known(paper_key)` says whether we have it.
    Returns (items, baseline_ids): baseline_ids are old citations to mark seen."""
    fresh, baseline = {}, set()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=baseline_days)).strftime("%Y-%m-%d")
    seen_seeds = _seen_seeds()
    for title, s in seeds.items():
        first_time = s["s2"] not in seen_seeds
        offset, n = 0, 0
        while True:
            try:
                r = http_json(f"{S2}/paper/{s['s2']}/citations?fields=externalIds,publicationDate"
                              f"&limit=1000&offset={offset}")
            except Exception as ex:
                log(f"citations failed for {title[:40]!r}: {ex}")
                break
            for c in r.get("data", []):
                p = c.get("citingPaper") or {}
                if not p.get("paperId"):
                    continue
                aid = (p.get("externalIds") or {}).get("ArXiv")
                key = aid or p["paperId"]
                if known(key):
                    continue
                n += 1
                if first_time and (p.get("publicationDate") or "0000") < cutoff:
                    baseline.add(key)
                else:
                    fresh.setdefault(p["paperId"], (key, title))
            if r.get("next") is None or offset + 1000 >= 9000:
                break
            offset = r["next"]
            time.sleep(1.2)
        seen_seeds.add(s["s2"])
        time.sleep(1.2)
    _save_seen_seeds(seen_seeds)
    log(f"s2 citations: {len(fresh)} new, {len(baseline)} baseline")
    items = []
    ids = list(fresh)
    for i in range(0, len(ids), 400):
        chunk = ids[i:i + 400]
        try:
            rows = http_json(f"{S2}/paper/batch?fields=title,abstract,authors,externalIds,publicationDate,url",
                             data={"ids": chunk})
        except Exception as ex:
            log(f"s2 batch failed: {ex}")
            continue
        for pid, p in zip(chunk, rows):
            if not p or not p.get("title"):
                continue
            key, seed_title = fresh[pid]
            aid = (p.get("externalIds") or {}).get("ArXiv")
            items.append(dict(id=safe_id(key), kind="paper", source="cites " + _short(seed_title),
                              title=p["title"], abstract=p.get("abstract") or "",
                              authors=[a["name"] for a in p.get("authors", [])],
                              url=f"https://arxiv.org/abs/{aid}" if aid else p.get("url"),
                              published=p.get("publicationDate"), arxiv_id=aid))
        time.sleep(1.2)
    return items, baseline


def _short(title):
    return title.split(":")[0][:40]


def _seen_seeds():
    p = DATA / "seen_seeds.json"
    return set(json.loads(p.read_text())) if p.exists() else set()


def _save_seen_seeds(s):
    (DATA / "seen_seeds.json").write_text(json.dumps(sorted(s)))


def rss_feed(name, url, kind, title_filter=None):
    feed = feedparser.parse(url)
    for e in feed.entries:
        if title_filter and not re.search(title_filter, e.get("title", "")):
            continue
        pub = e.get("published_parsed") or e.get("updated_parsed")
        body = e.get("summary", "") or (e.get("content") or [{}])[0].get("value", "")
        yield dict(id=safe_id("post-" + e.link.split("://", 1)[-1]), kind=kind, source=name,
                   title=_strip_html(e.get("title", "")), abstract=_strip_html(body)[:3000],
                   authors=[e["author"]] if e.get("author") else [], url=e.link,
                   published=time.strftime("%Y-%m-%d", pub) if pub else None, arxiv_id=None)
