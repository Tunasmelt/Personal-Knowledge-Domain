---
okf_version: "0.1"
title: "Agent authorization"
topic: agent-security
updated: 2026-12-24
active_claims: 4
generated: true
x-relations:
  - {type: related_to, target: agent-security/prompt-injection.md}
---

# Agent authorization

## Delegation and policy

- AgentGuard separates authentication from task-level authorization and enforces both outside the agent model. ([source](https://arxiv.org/abs/2612.36688 "AGENTGUARD: Authenticated Delegation and Just-in-Time Policy Synthesis for Securing LLM Agents")) ^c_49dd4b7d4195
- Across six LLMs on AgentDojo, AgentGuard cut injection success at the tool boundary to near zero while keeping utility within one point of the undefended agent. ([source](https://arxiv.org/abs/2612.36688 "AGENTGUARD: Authenticated Delegation and Just-in-Time Policy Synthesis for Securing LLM Agents")) ^c_1a42bd2fb64e
- AgentGuard's enforcement layer multiplies agent episode time by 5.6x. ([source](https://arxiv.org/abs/2612.36688 "AGENTGUARD: Authenticated Delegation and Just-in-Time Policy Synthesis for Securing LLM Agents")) ^c_a851b3a4f313

## OS-level capabilities

- Intent-driven capabilities are a proposed authorization abstraction that derives task-specific resource bounds from the user's prompt and enforces least-privilege access. ([source](https://arxiv.org/abs/2612.38895 "Securing Agentic AI with OS-Level Intent-Driven Capabilities")) ^c_9d56da577381

## Related

* related to: [[agent-security/prompt-injection]]
