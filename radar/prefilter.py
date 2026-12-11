"""Cheap, local screening: MiniLM similarity to positive prototypes, minus
similarity to the off-topic ones, plus a bonus for unmistakable keywords."""
import glob
import json
import os
import re
from pathlib import Path

import numpy as np

from .common import DATA

POSITIVE = [
    "gated delta rule linear attention recurrent layer with a matrix-valued state",
    "linear attention and state space models such as Mamba, GLA, RWKV, xLSTM and DeltaNet",
    "hybrid architecture mixing linear attention layers with softmax attention layers",
    "chunkwise parallel training algorithm and hardware-efficient kernel for linear recurrent models",
    "Muon optimizer orthogonalized updates via Newton-Schulz iteration",
    "second-order and preconditioned optimizers such as Shampoo and SOAP for neural network training",
    "spectral norm and steepest descent view of optimizers, hyperparameter transfer across model width",
    "new attention variant: gated attention, sparse attention, forget gate, attention sink removal",
    "positional encoding alternative to rotary position embeddings",
    "transformer architecture improvement: normalization, residual connections, initialization",
    "mixture-of-experts routing and load balancing in pretraining",
    "learning rate schedule, warmup and decay for large-scale pretraining",
    "training stability of large neural networks: loss spikes, logit growth, QK normalization",
    "scaling laws for model architectures and optimizers in pretraining",
    "Triton or CUDA kernel speeding up training of sequence models",
    "test-time memory layer that learns to memorize at inference",
    "expressivity and state tracking of linear RNNs and transformers",
]
NEGATIVE = [
    "reinforcement learning post-training of language models with verifiable rewards, GRPO, RLHF",
    "chain-of-thought reasoning benchmark for large language models on math and code",
    "LLM agents using tools, retrieval augmented generation, prompting",
    "instruction tuning, alignment and safety of chat assistants",
    "speculative decoding and KV cache compression for faster LLM serving",
    "multilingual tokenization and vocabulary for language models",
    "medical image segmentation with deep networks",
]
STRONG = re.compile(
    r"delta ?net|delta rule|gated delta|linear attention|linear rnn|state[- ]space|\bmamba|\brwkv|xlstm|"
    r"\bmuon\b|newton[- ]schulz|orthogonali[sz]ed|shampoo|\bsoap\b|\bμp\b|mup\b|hyperparameter transfer|"
    r"sparse attention|gated attention|attention sink|forget gate|chunkwise|flash ?attention|triton",
    re.I)


def _model():
    from sentence_transformers import SentenceTransformer
    snaps = glob.glob(os.path.expanduser(
        "~/.cache/huggingface/hub/models--sentence-transformers--all-MiniLM-L6-v2/snapshots/*/"))
    return SentenceTransformer(snaps[0] if snaps else "sentence-transformers/all-MiniLM-L6-v2", device="cpu")


_M = None


def embed(texts):
    global _M
    _M = _M or _model()
    return _M.encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False)


def text_of(it):
    return f"{it['title']}. {(it.get('abstract') or '')[:1200]}"


def prototypes():
    pos, neg = list(POSITIVE), list(NEGATIVE)
    seeds = DATA / "seeds.json"
    if seeds.exists():
        pos += [f"{s['title']}. {s['abstract'][:1200]}" for s in json.loads(seeds.read_text()).values()]
    votes = DATA / "votes.json"
    if votes.exists():
        for v in json.loads(votes.read_text()):
            (pos if v.get("v", 0) > 0 else neg).append(v.get("title", ""))
    return pos, neg


def score(items):
    """Adds it['prefilter'] to each item; returns the items."""
    if not items:
        return items
    pos, neg = prototypes()
    P, N = embed(pos), embed(neg)
    X = embed([text_of(it) for it in items])
    sp = np.sort(X @ P.T, axis=1)[:, -3:].mean(1)   # mean of the 3 nearest positives
    sn = (X @ N.T).max(1)
    for it, a, b in zip(items, sp, sn):
        bonus = 0.08 if STRONG.search(text_of(it)) else 0.0
        it["prefilter"] = float(a - 0.35 * max(0.0, b - a) + bonus)
    return items


def select(items, max_judged, min_similarity):
    """Papers above threshold (best first, capped); posts/code always pass."""
    score(items)
    papers = sorted((i for i in items if i["kind"] == "paper"), key=lambda i: -i["prefilter"])
    keep = [i for i in papers if i["prefilter"] >= min_similarity][:max_judged]
    return keep + [i for i in items if i["kind"] != "paper"]
