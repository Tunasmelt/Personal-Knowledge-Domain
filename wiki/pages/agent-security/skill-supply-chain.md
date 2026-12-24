---
okf_version: "0.1"
title: "Skill supply chain"
topic: agent-security
updated: 2026-12-24
active_claims: 2
generated: true
---

# Skill supply chain

## Attack surface

- Agent skills are a software supply-chain surface that can combine instructions, activation metadata, permissions, dependencies and executable helper code. ([source](https://arxiv.org/abs/2612.38115 "SkillSpector: A Pre-Publication Security Control for Agent Skills")) ^c_e48347e716eb

## Scanning

- SkillSpector scans skill bundles with static pattern detectors, AST and taint analyzers, manifest, metadata-poisoning and supply-chain checks, plus optional LLM-based analyzers. ([source](https://arxiv.org/abs/2612.38115 "SkillSpector: A Pre-Publication Security Control for Agent Skills")) ^c_7cfe9333e22a
