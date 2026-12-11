# Paper Radar

Daily digest of new papers on linear attention / Gated DeltaNet, Muon-family
optimizers, kernels, attention variants and general architecture/training
improvements, ranked by a Claude judge and published to a claude.ai artifact.

```
fetch ──> prefilter ──> judge ──> author check ──> publish
arXiv RSS     MiniLM        claude -p      Semantic         artifact db
S2 citations  similarity    (criteria.md,  Scholar ids,     days/<date>,
blogs, repos  top ~200      JSON schema)   h-index, ★watch  meta/index
```

- `config.toml`: sources, seed papers, thresholds, judge model, artifact URL
- `criteria.md`: what to keep and drop; the judge reads it verbatim
- `watchlist.txt`: extra authors to boost (names or S2 author ids); seed-paper
  first/last authors are watched automatically
- `data/`: sqlite state, resolved seeds, pulled votes (not in git)

Votes on the page ("Useful" / "Not for me") are pulled back on every publish and
feed both the prefilter prototypes and the judge prompt.

```sh
uv run python -m radar.run --no-publish   # run everything except the artifact write
journalctl --user -u paper-radar           # logs of the daily timer
```
