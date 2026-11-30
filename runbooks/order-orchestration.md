+++
slug = "order-orchestration"
version = 1
title = "Order orchestration"
service = "order-service"
tags = ["checkout", "tracing", "latency"]
+++
# Order orchestration

## Checkout trace path {#checkout-path}

Follow the Gateway server span to the Order server span via the Gateway
client span. Within Order, correlate calls to Inventory availability and
Payment authorization using trace and parent-span IDs. Compare child span
duration with total Order duration to identify the dominant dependency.

## Missing payment span {#missing-payment}

When Payment spans are missing, check whether Inventory failed before the
Order Service reached authorization. Distinguish a short-circuited checkout
from incomplete span export by inspecting service logs for the same trace.

## Order service error rate {#order-errors}

Compare error counts and request counts for Order in aligned windows. Verify
upstream status at the Gateway and inspect downstream spans. Correlate a
sample of failures with the deployed version before proposing a cause.
