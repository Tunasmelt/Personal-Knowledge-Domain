---
okf_version: "0.1"
title: "Agent authorization"
topic: agent-security
updated: 2026-12-27
active_claims: 1
generated: true
x-relations:
  - {type: related_to, target: agent-security/prompt-injection.md}
---

# Agent authorization

## Findings

- AuthDiff found that all eleven evaluated agent models exhibit authorization drift under Progent; on GPT-5.6-Luna its online guard reduced drift events per update by 86.9%. ([source](https://arxiv.org/abs/2612.29904 "AuthDiff: Measuring and Constraining Authorization Drift in LLM Agents")) ^c_d388d6ba34e0

## Related

* related to: [[agent-security/prompt-injection]]
