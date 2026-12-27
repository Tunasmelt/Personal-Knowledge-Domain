---
okf_version: "0.1"
title: "Vector indexing"
topic: retrieval-knowledge-graphs
updated: 2026-12-27
active_claims: 1
generated: true
---

# Vector indexing

## Findings

- In Qdrant 1.21, PiPNN is the new default indexing algorithm and builds the HNSW graph 5 to 8 times faster than classic HNSW, with slightly higher recall, according to Qdrant. ([source](https://qdrant.tech/blog/qdrant-1.21.x/ "Qdrant 1.21 - Faster Indexing & Approximate Sparse Search")) ^c_c6faad3d6285
