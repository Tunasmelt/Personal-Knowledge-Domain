---
okf_version: "0.1"
title: "Revocation and deletion"
topic: agent-memory
updated: 2026-12-27
active_claims: 2
generated: true
---

# Revocation and deletion

## Findings

- When a source is revoked, Graphiti leaks a revoked claim through shared summaries and Mem0 loses claims that other sources still state, while Cognee exhibited neither error at the level the study's retrieval reached. ([source](https://arxiv.org/abs/2612.28144 "Losing Track of Sources: Measuring and Preventing Revocation Errors in Agent Memory Systems")) ^c_da657f4cb7d9
- In the Remnant audit, a complete cascade removed every copy of a deleted fact, but with a single retained entry naming a well-known landmark the deleted city was still recovered in 98.5% of requests. ([source](https://arxiv.org/abs/2612.41075 "Decomposing the Residue of Deletion Requests in Agent Memory")) ^c_595df0edb819
