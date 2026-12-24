---
okf_version: "0.1"
title: "Prompt injection"
topic: agent-security
updated: 2026-12-24
active_claims: 4
generated: true
---

# Prompt injection

## Multi-agent systems

- With single-agent information-flow control such as FIDES, an attack blocked within one agent can succeed across two agents because the data loses its untrusted label between them. ([source](https://arxiv.org/abs/2612.37946 "Beyond a Single Agent: Information-Flow Control Against Prompt Infection in Multi-Agent LLM Systems")) ^c_0c5cd30596dd
- MASIF reduced attack success to at most 0.6% across three open-weight models, and to zero with an additional per-tool argument rule. ([source](https://arxiv.org/abs/2612.37946 "Beyond a Single Agent: Information-Flow Control Against Prompt Infection in Multi-Agent LLM Systems")) ^c_d21905dd387b

## Detection

- CPD Online detects attack-induced distribution shifts rather than malicious intent, so it screens for optimized suffixes rather than defending against injection in general. ([source](https://arxiv.org/abs/2612.36512 "Entropy Signatures of Adversarial Suffixes for Indirect Prompt Injection in Tool-Using LLM Agents")) ^c_e19a33c75c15

## Model-level defenses

- Across five Llama and Qwen models, DepthGate consistently improved instruction-data separation. ([source](https://arxiv.org/abs/2612.36208 "DepthGate: Depth-Aware Gated Steering for Instruction-Data Separation in LLMs")) ^c_c31c311d5ded
