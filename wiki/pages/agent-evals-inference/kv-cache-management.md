---
okf_version: "0.1"
title: "Kv cache management"
topic: agent-evals-inference
updated: 2026-12-27
active_claims: 2
generated: true
---

# Kv cache management

## Findings

- Coda, a lossless KV cache offloading engine built within vLLM, improves token generation throughput over vLLM by 1.30x-2.79x on H100 NVL and 2.16x-3.44x on GH200. ([source](https://arxiv.org/abs/2612.22688 "Coda: Efficient Long-Context LLM Serving via Lossless KV Cache Offloading")) ^c_724136820921
- Perry, a KV cache restoration engine, reduces mean time to first token by 15%-96% and mean end-to-end latency by 5%-92% over state-of-the-art approaches. ([source](https://arxiv.org/abs/2612.29939 "Reducing KV Cache Restoration Stalls in LLM Serving")) ^c_18a3f9e541f3
