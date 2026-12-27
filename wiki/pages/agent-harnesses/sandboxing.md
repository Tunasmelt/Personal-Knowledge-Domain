---
okf_version: "0.1"
title: "Sandboxing"
topic: agent-harnesses
updated: 2026-12-27
active_claims: 1
generated: true
---

# Sandboxing

## Findings

- Firecracker provides a separate kernel for every sandbox, while gVisor also runs on cloud VMs without KVM and gives the sandbox access to an NVIDIA GPU. ([source](https://e2b.dev/resources/firecracker-vs-gvisor-for-ai-agent-sandboxes "Firecracker vs. GVisor for AI Agent Sandboxes")) ^c_be4ba66c916d
