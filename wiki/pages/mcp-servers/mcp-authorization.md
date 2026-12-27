---
okf_version: "0.1"
title: "Mcp authorization"
topic: mcp-servers
updated: 2026-12-27
active_claims: 2
generated: true
x-relations:
  - {type: related_to, target: agent-security/agent-authorization.md}
---

# Mcp authorization

## Findings

- Many MCP hosts remember a user's approval under the tool's name; in more than a quarter of replayed tool-list changes, the new definition accepted an argument the stored definition rejects. ([source](https://arxiv.org/abs/2612.25397 "The Name Is Not the Tool: Measuring Stale Authority in the Model Context Protocol")) ^c_94ba20d1b61c
- In Agent Identity Fabric, the median time from revocation to the first rejected tool call was 25.05 s with a 25 s cache lifetime and 4.10 s without caching. ([source](https://arxiv.org/abs/2612.25435 "Agent Identity Fabric (AIF): A Distributed Trust Architecture for Agentic AI")) ^c_44d68d45bb74

## Related

* related to: [[agent-security/agent-authorization]]
