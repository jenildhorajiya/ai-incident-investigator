+++
slug = "inventory-availability"
version = 1
title = "Inventory availability"
service = "inventory-service"
tags = ["checkout", "database", "cache"]
+++
# Inventory availability

## Database pool contention {#database-pool}

Inspect inventory database read spans for pool acquisition timeouts. Compare
active connections, pending acquisitions, and query duration over the same
time window. Check whether successful requests share the same process as
requests that exhausted the pool deadline.

## Cache failure and fallback {#cache-fallback}

Correlate failed cache-read spans with database reads on the same request.
Successful checkout responses can coexist with a broken cache when database
fallback works. Check the cache error rate, fallback latency, and database
capacity. Preserve a trace spanning the failed read and successful fallback.

## Inventory endpoint unavailable {#unavailable}

Find Inventory spans returning HTTP 503 and confirm whether Order propagated
the failure. Check service health and compare error counts to the baseline.
Review recent changes before restoring traffic.
