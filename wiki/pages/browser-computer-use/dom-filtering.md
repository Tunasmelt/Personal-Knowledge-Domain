---
okf_version: "0.1"
title: "Dom filtering"
topic: browser-computer-use
updated: 2026-12-27
active_claims: 1
generated: true
---

# Dom filtering

## Findings

- Filtering non-interactive elements out of DOM snapshots made the mean snapshot 56% smaller; pooled success was 60.3% against 57.1% unfiltered on 42 WebArena tasks, a difference that was not statistically significant (p = 0.29). ([source](https://arxiv.org/abs/2612.38033 "Beyond Markup: Interactivity-Aware DOM Filtering for LLM-Based Web Agents")) ^c_30eaeab93533
