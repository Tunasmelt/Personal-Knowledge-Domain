---
okf_version: "0.1"
title: "Prompt caching"
topic: agent-harnesses
updated: 2026-12-27
active_claims: 1
generated: true
---

# Prompt caching

## Findings

- In one developer's production agent workspace, 89.9% of prompt tokens were served from cache; cache writes were only 9.3% of prompt tokens but accounted for 54-68% of input spend. ([source](https://arxiv.org/abs/2612.25352 "Frames: The Prompt Cache as a Third Category of Agent Context, Beside Memory and Skills")) ^c_07bc5763f5f2
