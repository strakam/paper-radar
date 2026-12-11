"""One-off: the NeurIPS/ICML/ICLR 2026 entry, from the abstracts-2026 dataset.
Prefiltered top 400 judged into data/calib_judged.json; this adds the author
check and writes the doc (published with the next run's push)."""
import ast
import json

from . import authors, publish
from .common import DATA, config, db, log, safe_id
from .sources import resolve_seeds

DOC_ID = "conf-2026"


def main():
    cfg, con = config(), db()
    items = json.loads((DATA / "calib_judged.json").read_text())
    judged = {}
    for it in items:
        raw = it.pop("raw")
        au = raw.get("authors") or []
        it["authors"] = ast.literal_eval(au) if isinstance(au, str) else au
        af = raw.get("affiliations") or []
        it["affiliations"] = ast.literal_eval(af) if isinstance(af, str) else af
        oral = str(raw.get("oral")) == "True"
        it["source"] = f"{(raw.get('conference') or '').upper()} 2026" + (" · oral" if oral else "")
        it["url"] = raw.get("openreview_url") or raw.get("virtual_url")
        it["id"] = safe_id("c26-" + it["id"])
        j = it.pop("judgment", None)
        if j:
            judged[it["id"]] = j
    kept = [i for i in items if judged.get(i["id"], {}).get("verdict") == "keep"]
    log(f"backfill: {len(kept)} kept of {len(items)}")
    authors.check(con, kept, resolve_seeds(cfg["semantic_scholar"]["seeds"]))
    d = cfg["digest"]
    doc = publish.build_day(DOC_ID, "NeurIPS · ICML · ICLR 2026", kept, judged,
                            dict(fetched=20909, screened=len(judged)), d["top_n"], d["watch_boost"])
    (DATA / f"{DOC_ID}.json").write_text(json.dumps(doc, ensure_ascii=False))
    publish.update_index(doc)
    log(f"wrote {DOC_ID}: {doc['counts']}, {len(json.dumps(doc).encode()) // 1024} KiB")


if __name__ == "__main__":
    main()
