"""Build the artifact's db documents and write them through Claude Code
(ArtifactData is a Claude Code tool, so a short Claude session does the write)."""
import json
import shlex
import shutil
import subprocess
import time
from datetime import datetime

from .common import DATA, ROOT, log

OUT = DATA / "publish"
MAX_DOC = 230_000  # db documents are capped at 256 KiB


def card(it, j):
    a = it.get("authors_info") or {}
    authors = a.get("authors") or [dict(n=n, h=None, aff=None, w=False) for n in it.get("authors") or []]
    return dict(id=it["id"], kind=it["kind"], title=it["title"], url=it.get("url"), source=it["source"],
                published=it.get("published"), abstract=(it.get("abstract") or "")[:1800],
                authors=authors[:12], n_authors=len(authors), max_h=a.get("max_h"), insts=a.get("insts") or [],
                watch=a.get("watch") or [], score=j["score"], tags=j["tags"], why=j["why"],
                evidence=j["evidence"], scale=j["scale"])


def build_day(day_id, label, items, judgments, counts, top_n, watch_boost):
    kept = []
    for it in items:
        j = judgments.get(it["id"])
        if j and j["verdict"] == "keep":
            c = card(it, j)
            c["rank_score"] = j["score"] + (watch_boost if c["watch"] else 0)
            kept.append(c)
    kept.sort(key=lambda c: -c["rank_score"])
    doc = dict(id=day_id, label=label, generated_at=datetime.now().astimezone().isoformat(timespec="minutes"),
               counts=dict(counts, kept=len(kept)), top_n=top_n, items=kept)
    # fit under the document cap: shorten abstracts of the tail, then drop the tail
    for c in kept[top_n:]:
        if len(json.dumps(doc, ensure_ascii=False).encode()) <= MAX_DOC:
            break
        c["abstract"] = c["abstract"][:500]
    while len(json.dumps(doc, ensure_ascii=False).encode()) > MAX_DOC and len(kept) > top_n:
        kept.pop()
        doc["truncated"] = True
    return doc


def index_entry(doc):
    return dict(id=doc["id"], label=doc["label"], kept=doc["counts"]["kept"],
                screened=doc["counts"].get("screened"), fetched=doc["counts"].get("fetched"),
                top=[c["title"] for c in doc["items"][:3]])


def update_index(doc):
    """data/index.json is the source of truth; returns the meta/index doc."""
    p = DATA / "index.json"
    idx = json.loads(p.read_text()) if p.exists() else {"days": []}
    idx["days"] = [d for d in idx["days"] if d["id"] != doc["id"]] + [index_entry(doc)]
    idx["days"].sort(key=lambda d: d["id"], reverse=True)
    p.write_text(json.dumps(idx, ensure_ascii=False, indent=1))
    return idx


PUBLISH_PROMPT = """Paper Radar publish step. Use the ArtifactData tool (load it with ToolSearch first). Do exactly:

1. ArtifactData action "batch", url "{url}", writes:
{writes}

2. ArtifactData action "list", url "{url}", collection "votes", query {{"limit": 1000}}, out_dir "{votes_dir}".

3. Write the file {marker} containing OK, or FAILED: <the error message> if a call failed.

Do nothing else."""


def write_docs(docs):
    """Write (collection, doc_id, dict) docs to data/publish/; returns batch writes."""
    OUT.mkdir(exist_ok=True)
    writes = []
    for coll, doc_id, data in docs:
        f = OUT / f"{coll}__{doc_id}.json"
        f.write_text(json.dumps(data, ensure_ascii=False))
        writes.append(dict(op="set", collection=coll, doc_id=doc_id, file_path=str(f)))
    return writes


def push(url, docs, timeout=900):
    """docs: list of (collection, doc_id, dict). Writes them and pulls votes.

    Artifact tools are off in `claude -p`, so this starts a short interactive
    session in a detached tmux pane, waits for its marker file, then closes it.
    The project folder must have been trusted once in an interactive `claude`."""
    writes = write_docs(docs)
    marker, votes_dir = OUT / "DONE", DATA / "votes_raw"
    marker.unlink(missing_ok=True)
    shutil.rmtree(votes_dir / "votes", ignore_errors=True)  # un-voted papers must disappear
    prompt = OUT / "prompt.txt"
    prompt.write_text(PUBLISH_PROMPT.format(url=url, writes=json.dumps(writes, indent=1),
                                            votes_dir=votes_dir, marker=marker))
    session = f"radar-pub-{int(time.time())}"
    cmd = (f"cd {shlex.quote(str(ROOT))} && claude --model sonnet --allowedTools ArtifactData ToolSearch "
           f"{shlex.quote(f'Edit({OUT}/**)')} -- \"$(cat {shlex.quote(str(prompt))})\"")
    subprocess.run(["tmux", "new-session", "-d", "-s", session, "-x", "200", "-y", "50", cmd], check=True)
    result, t0 = None, time.time()
    while time.time() - t0 < timeout:
        if marker.exists():
            result = marker.read_text().strip()
            break
        pane = subprocess.run(["tmux", "capture-pane", "-p", "-t", session], capture_output=True, text=True).stdout
        if "trust this folder" in pane:
            result = (f"FAILED: folder not trusted yet. Run `claude` once in {ROOT} and choose "
                      "'Yes, I trust this folder'.")
            break
        time.sleep(5)
    if result is None:
        pane = subprocess.run(["tmux", "capture-pane", "-p", "-t", session], capture_output=True, text=True).stdout
        result = "FAILED: timed out. Last screen:\n" + "\n".join(l for l in pane.splitlines() if l.strip())[-1500:]
    subprocess.run(["tmux", "kill-session", "-t", session], capture_output=True)
    ok = result.startswith("OK")
    log(f"publish {'ok' if ok else 'FAILED'}: {len(docs)} docs -> {url} | {result[:500]}")
    if ok:
        _collect_votes(votes_dir)
    return ok


def _collect_votes(votes_dir):
    votes = []
    for f in sorted((votes_dir / "votes").glob("*.json")) if (votes_dir / "votes").exists() else []:
        try:
            d = json.loads(f.read_text())
            d = d.get("data", d)
            if d.get("title") and d.get("v"):
                votes.append(dict(id=f.stem, v=d["v"], title=d["title"], at=d.get("at")))
        except Exception:
            pass
    votes.sort(key=lambda v: v.get("at") or "")
    (DATA / "votes.json").write_text(json.dumps(votes, ensure_ascii=False, indent=1))
    log(f"votes: {sum(v['v'] > 0 for v in votes)} up, {sum(v['v'] < 0 for v in votes)} down")
