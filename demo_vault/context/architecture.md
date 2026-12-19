---
title: Architecture
owner: Priya Shah
last_verified: 2026-11-20
---

# Architecture

Three services behind one gateway: `orders`, `billing` and `notify`. Each owns its own database. Nothing reads another service's tables.

## Messaging

Services talk through a queue. Messages are at-least-once, so every handler must be idempotent.

## Data

Postgres for everything transactional. Reporting reads a nightly replica, never production.
