---
okf_version: "0.1"
title: "Context compaction"
topic: agent-harnesses
updated: 2026-12-27
active_claims: 1
generated: true
---

# Context compaction

## Findings

- Compaction in an agent harness can discard a file the model needs, and reading it again can trigger another compaction that discards a different file; such loops were reproduced in six released harnesses at selected settings. ([source](https://arxiv.org/abs/2612.29384 "Self-Induced Livelock in LLM Agent Harnesses")) ^c_a07c9fcfe55f
