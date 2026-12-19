---
title: "0001 One database per service"
owner: Priya Shah
last_verified: 2026-06-01
status: accepted
---

# 0001 One database per service

## Context

Shared tables coupled every release to every other team's release.

## Decision

Each service owns its database. Other services read through its API or its events.

## Consequences

Reporting needs a replica and a pipeline. Cross-service joins are gone, on purpose.
