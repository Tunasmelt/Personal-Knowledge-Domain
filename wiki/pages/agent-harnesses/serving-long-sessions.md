---
okf_version: "0.1"
title: "Serving long sessions"
topic: agent-harnesses
updated: 2026-12-24
active_claims: 2
generated: true
---

# Serving long sessions

## KV caching

- Multi-turn LLM applications such as coding agents and tool-use workflows accumulate large key-value caches that routinely overflow GPU HBM. ([source](https://arxiv.org/abs/2612.35756 "DemandKV: Learned Sparse Attention with Tiered KV Caching for LLM Serving")) ^c_da9528276366
- DemandKV matches Full-KV macro-average accuracy across five benchmarks and delivers 1.23x-3.39x higher goodput than SGLang-HiCache. ([source](https://arxiv.org/abs/2612.35756 "DemandKV: Learned Sparse Attention with Tiered KV Caching for LLM Serving")) ^c_82c3fba117f7
