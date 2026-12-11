# What I want

I build sequence models that are not language models. I read ML papers for **general
architecture and training improvements** that I can carry over to my own models.
Almost all of this work is published as language-model research. That is fine:
judge the *mechanism*, not the data it was tested on.

## Keep (by priority)

1. **Delta rule / linear attention / recurrent layers**: Gated DeltaNet and its
   descendants (KDA, DeltaProduct, GDN2…), GLA, Mamba/SSMs, RWKV, xLSTM,
   test-time-memory layers (Titans-style), hybrids of linear and softmax attention,
   expressivity/state-tracking analyses of these layers.
2. **Optimizers**: Muon and the orthogonalized/spectral family (Dion, Scion,
   NorMuon, PolarGrad…), Shampoo/SOAP, Adam variants. Theory of why they work,
   scaling behaviour, distributed implementations, hyperparameter transfer.
3. **Speedups for these architectures**: chunkwise/parallel scan algorithms,
   Triton/CUDA/TK kernels, sequence parallelism, training-throughput work, and
   efficient step-by-step (recurrent/streaming) inference.
4. **Attention variants**: gated attention, sparse attention (NSA, MoBA…),
   forget gates, attention sinks, positional encodings (RoPE alternatives, PaTH),
   differential attention, MLA.
5. **Other general architecture/training improvements**: normalization, residual
   and gating design, MoE routing, initialization, learning-rate schedules,
   μP/hyperparameter transfer, training stability, pretraining scaling laws.

## Drop

- The contribution only makes sense for language: tokenizers/vocabulary,
  reasoning/math/code benchmarks as the point, instruction tuning, alignment,
  chat, multilingual, agents, RAG, prompting.
- RL post-training of any kind (RLHF, DPO, GRPO, RLVR, reward models).
- Text-generation inference tricks: speculative decoding, sampling, chat
  KV-cache eviction/compression for serving.
- Applications that merely *use* these layers (e.g. "Mamba for medical image
  segmentation") without improving the layer, optimizer or training recipe.
- Time-series foundation models that are plain transformers with no
  architectural or training novelty.

## Scoring

- 85–100: directly about priorities 1–3 with a real new idea or strong evidence.
- 65–84: solid general improvement (priority 4–5), or a useful analysis of 1–3.
- 40–64: tangential but possibly useful; mention only if little else.
- below 40: drop.
