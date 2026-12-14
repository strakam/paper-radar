"""Author check: resolve authors to Semantic Scholar ids (via the paper, never by
name alone), fetch h-index/affiliations, and flag watchlist authors."""
import json
import time
import urllib.parse
from collections import Counter
from datetime import date

from . import insts as inst
from .common import DATA, ROOT, http_json, log
from .sources import S2


def watchlist(seeds):
    """S2 ids: first/last authors of every seed plus anyone on >= 2 seeds,
    plus names or ids listed in watchlist.txt."""
    ids, names = set(), set()
    count = Counter(a for s in seeds.values() for a in {x[0] for x in s["authors"] if x[0]})
    for s in seeds.values():
        au = [a for a in s["authors"] if a[0]]
        if au:
            ids |= {au[0][0], au[-1][0]}
    ids |= {a for a, n in count.items() if n >= 2}
    # also match by name: S2 often has several profiles for one person
    names |= {n.lower() for s in seeds.values() for a, n in s["authors"] if a in ids}
    p = ROOT / "watchlist.txt"
    if p.exists():
        for line in p.read_text().splitlines():
            line = line.split("#")[0].strip()
            if line.isdigit():
                ids.add(line)
            elif line:
                names.add(line.lower())
    return ids, names


def _paper_authors(items):
    """{item_id: [(s2_author_id, name)]} via arXiv id batch, else title match."""
    out = {}
    with_arxiv = [i for i in items if i.get("arxiv_id")]
    for k in range(0, len(with_arxiv), 400):
        chunk = with_arxiv[k:k + 400]
        try:
            rows = http_json(f"{S2}/paper/batch?fields=authors", data={"ids": [f"ARXIV:{i['arxiv_id']}" for i in chunk]})
        except Exception as ex:  # S2 answers 400 when it knows none of the ids yet
            log(f"author lookup: S2 has none of {len(chunk)} papers yet ({ex}); retried on later runs")
            continue
        for it, p in zip(chunk, rows):
            if p and p.get("authors"):
                out[it["id"]] = [(a.get("authorId"), a["name"]) for a in p["authors"]]
        time.sleep(1.2)
    for it in items:
        if it["id"] in out or it.get("arxiv_id") or it["kind"] != "paper":
            continue
        try:
            r = http_json(f"{S2}/paper/search/match?query={urllib.parse.quote(it['title'][:300])}&fields=title,authors")
            p = r["data"][0]
            out[it["id"]] = [(a.get("authorId"), a["name"]) for a in p.get("authors", [])]
        except Exception:
            pass
        time.sleep(1.2)
    return out


def _author_stats(con, ids):
    today = date.today().isoformat()
    fresh = {r["s2_id"] for r in con.execute(
        f"select s2_id, fetched_at from authors where s2_id in ({','.join('?' * len(ids))})", list(ids))
        if r["fetched_at"] >= date.fromordinal(date.today().toordinal() - 30).isoformat()} if ids else set()
    need = [a for a in ids if a not in fresh]
    for k in range(0, len(need), 900):
        chunk = need[k:k + 900]
        try:
            rows = http_json(f"{S2}/author/batch?fields=name,hIndex,paperCount,citationCount,affiliations",
                             data={"ids": chunk})
        except Exception as ex:
            log(f"author batch failed: {ex}")
            continue
        for aid, a in zip(chunk, rows):
            if a:
                con.execute("insert or replace into authors values(?,?,?,?,?,?,?)",
                            (aid, a.get("name"), a.get("hIndex"), a.get("paperCount"), a.get("citationCount"),
                             json.dumps(a.get("affiliations") or []), today))
        con.commit()
        time.sleep(1.2)
    return {r["s2_id"]: r for r in con.execute(
        f"select * from authors where s2_id in ({','.join('?' * len(ids))})", list(ids))} if ids else {}


def check(con, items, seeds):
    """Adds it['authors_info'] = {"authors": [{n,h,aff,w}], "max_h", "insts", "watch": [names]}."""
    todo = [i for i in items if not con.execute("select 1 from author_info where item_id=?", (i["id"],)).fetchone()]
    resolved = _paper_authors(todo) if todo else {}
    stats = _author_stats(con, sorted({a for au in resolved.values() for a, _ in au if a}))
    wids, wnames = watchlist(seeds)
    inst.fetch(con, items)
    for it in todo:
        au = resolved.get(it["id"])
        if au is None:
            continue  # not on S2 yet; retried on a later run
        info = []
        for aid, name in au:
            s = stats.get(aid)
            aff = json.loads(s["affiliations"])[:1] if s else []
            info.append(dict(id=aid, n=name, h=s["hindex"] if s else None, aff=aff[0] if aff else None))
        con.execute("insert or replace into author_info values(?,?,?)",
                    (it["id"], json.dumps(info, ensure_ascii=False), date.today().isoformat()))
    con.commit()
    for it in items:
        r = con.execute("select authors from author_info where item_id=?", (it["id"],)).fetchone()
        # names only when S2 doesn't have the paper yet
        info = json.loads(r[0]) if r else [dict(n=n, h=None, aff=None) for n in it.get("authors") or []]
        for a in info:
            a["w"] = bool(a.pop("id", None) in wids or a["n"].lower() in wnames)
        insts = inst.attach(con, it, info)
        hs = [a["h"] for a in info if a["h"] is not None]
        it["authors_info"] = dict(authors=info, max_h=max(hs) if hs else None, insts=insts[:8],
                                  watch=[a["n"] for a in info if a["w"]], resolved=bool(r))
    log(f"authors: {len(resolved)}/{len(todo)} newly resolved, "
        f"{sum(1 for i in items if i['authors_info']['insts'])}/{len(items)} with institutions, "
        f"{sum(1 for i in items if i['authors_info']['watch'])} with watchlist authors")
    return items
