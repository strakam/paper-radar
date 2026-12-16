"""Daily run: fetch -> prefilter -> judge -> author check -> publish.

    uv run python -m radar.run              # full daily run
    uv run python -m radar.run --no-publish # everything but the artifact write
"""
import argparse
import json
import time
from datetime import date, timedelta

from . import authors, judge, prefilter, publish, sources
from .common import config, db, http, log, norm_title


def wait_for_network(timeout=600):
    """The timer can fire the moment the laptop wakes, before Wi-Fi is back."""
    t0 = time.time()
    while True:
        try:
            http("https://rss.arxiv.org/", retries=1, timeout=15)
            return
        except Exception as ex:
            if time.time() - t0 > timeout:
                raise RuntimeError(f"no network after {timeout}s: {ex}")
            log("waiting for network...")
            time.sleep(20)


def add_items(con, its, today, cutoff=None, by_published=False):
    """Insert unseen items. `by_published` files them under their own date
    (arXiv's announcement day) instead of the day this run happened."""
    new = []
    for it in its:
        day = (it.get("published") or today) if by_published else today
        if cutoff and (it.get("published") or "9999") < cutoff:
            status = "baseline"
        else:
            status = "new"
        tkey = norm_title(it["title"])
        if con.execute("select 1 from items where id=? or (tkey=? and tkey!='')", (it["id"], tkey)).fetchone():
            continue
        con.execute("insert into items(id,kind,source,title,abstract,authors,url,published,arxiv_id,tkey,"
                    "first_seen,status) values(?,?,?,?,?,?,?,?,?,?,?,?)",
                    (it["id"], it["kind"], it["source"], it["title"], it.get("abstract"),
                     json.dumps(it.get("authors") or [], ensure_ascii=False), it.get("url"),
                     it.get("published"), it.get("arxiv_id"), tkey, day, status))
        if status == "new":
            new.append(it)
    con.commit()
    return new


def row_item(r):
    it = dict(r)
    it["authors"] = json.loads(it["authors"] or "[]")
    return it


def fetch(con, cfg, today):
    n = 0
    n += len(add_items(con, sources.arxiv_rss(cfg["arxiv"]["categories"], cfg["arxiv"]["announce_types"]), today,
                       by_published=True))
    seeds = sources.resolve_seeds(cfg["semantic_scholar"]["seeds"])
    known = lambda key: con.execute("select 1 from items where id=? or arxiv_id=?", (key, key)).fetchone()
    cites, baseline = sources.s2_citations(seeds, known, cfg["semantic_scholar"]["baseline_days"])
    for key in baseline:
        con.execute("insert or ignore into items(id,kind,first_seen,status) values(?,?,?,?)",
                    (key, "paper", today, "baseline"))
    n += len(add_items(con, cites, today))
    cutoff = (date.today() - timedelta(days=cfg["semantic_scholar"]["baseline_days"])).isoformat()
    for f in cfg.get("feeds", []):
        try:
            its = list(sources.rss_feed(f["name"], f["url"], f["kind"], f.get("title_filter")))
        except Exception as ex:
            log(f"feed failed {f['name']}: {ex}")
            continue
        n += len(add_items(con, its, today, cutoff))
    log(f"fetched {n} new items")
    return seeds


def load_judgments(con, ids):
    out = {}
    for r in con.execute(f"select * from judgments where item_id in ({','.join('?' * len(ids))})", ids):
        out[r["item_id"]] = dict(verdict=r["verdict"], score=int(r["score"]), tags=json.loads(r["tags"]),
                                 why=r["why"], evidence=r["evidence"], scale=r["scale"])
    return out


def day_doc(con, cfg, day, seeds):
    rows = [row_item(r) for r in con.execute("select * from items where first_seen=? and status!='baseline'", (day,))]
    judged = load_judgments(con, [i["id"] for i in rows]) if rows else {}
    kept = [i for i in rows if judged.get(i["id"], {}).get("verdict") == "keep"]
    authors.check(con, kept, seeds)
    counts = dict(fetched=len(rows), screened=len(judged))
    d = cfg["digest"]
    return publish.build_day(day, None, kept, judged, counts, d["top_n"], d["watch_boost"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-publish", action="store_true")
    ap.add_argument("--day", default=date.today().isoformat())
    args = ap.parse_args()
    cfg, con, today = config(), db(), args.day

    wait_for_network()
    seeds = fetch(con, cfg, today)

    pending = [row_item(r) for r in con.execute("select * from items where status='new'")]
    pf = cfg["prefilter"]
    chosen = prefilter.select(pending, pf["max_judged"], pf["min_similarity"])
    chosen_ids = {i["id"] for i in chosen}
    for it in pending:
        con.execute("update items set prefilter=?, status=? where id=?",
                    (it.get("prefilter"), "screened" if it["id"] in chosen_ids else "filtered", it["id"]))
    con.commit()
    log(f"prefilter: {len(chosen)} of {len(pending)} go to the judge")

    jc = cfg["judge"]
    res = judge.judge(chosen, jc["model"], jc["batch_size"], jc["parallel"])
    ch = judge.criteria_hash()
    for iid, j in res.items():
        con.execute("insert or replace into judgments values(?,?,?,?,?,?,?,?,?,?)",
                    (iid, today, j["verdict"], j["score"], json.dumps(j["tags"]), j["why"], j["evidence"],
                     j["scale"], jc["model"], ch))
        con.execute("update items set status='judged' where id=?", (iid,))
    con.commit()

    # every day that got newly judged items (a missed run's leftovers keep their own
    # day), plus the last 3 days again if a kept paper still lacks authors or institutions
    judged_days = {r[0] for r in con.execute(
        f"select distinct first_seen from items where id in ({','.join('?' * len(res))})", list(res))} if res else set()
    days = sorted(judged_days | {today}, reverse=True) + [r[0] for r in con.execute(
        "select distinct i.first_seen from items i join judgments j on j.item_id=i.id "
        "left join author_info a on a.item_id=i.id left join inst_info n on n.item_id=i.id "
        "where j.verdict='keep' and (a.item_id is null or (i.arxiv_id is not null and "
        "(n.item_id is null or n.source!='openalex'))) "
        "and i.first_seen<? and i.first_seen>=? and i.kind='paper'",
        (today, (date.fromisoformat(today) - timedelta(days=3)).isoformat())) if r[0] not in judged_days]
    docs = []
    for day in days:
        doc = day_doc(con, cfg, day, seeds)
        if doc["counts"]["fetched"] == 0:
            continue
        idx = publish.update_index(doc)
        docs.append(("days", day, doc))
        log(f"{day}: {doc['counts']}")
    if not docs:
        log("nothing new today")
        return
    docs.append(("meta", "index", idx))
    if args.no_publish or not cfg["artifact"]["url"]:
        publish.write_docs(docs)
        log(f"publish skipped (no artifact url or --no-publish); docs in {publish.OUT}")
        return
    publish.push(cfg["artifact"]["url"], docs)


if __name__ == "__main__":
    main()
