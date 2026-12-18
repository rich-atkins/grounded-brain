---
title: Deploy runbook
owner: Tom Okafor
last_verified: 2026-10-05
---

# Deploy runbook

Merge to `main` triggers build, test and a staged rollout.

## Canary

5% of traffic for 30 minutes, then full rollout if the error budget holds.

## Rollback

Re-run the previous release's pipeline. A rollback takes about 90 seconds.
