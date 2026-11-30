+++
slug = "payment-authorization"
version = 1
title = "Payment authorization"
service = "payment-service"
tags = ["checkout", "latency", "payments"]
+++
# Payment authorization

## Slow authorization {#slow-authorization}

Use the checkout trace to compare the Payment authorization span with its
parent Order call. Compare request duration and error counters across the
incident and baseline windows. If Payment dominates checkout duration,
check dependency timing and recent change history. Report the delay separately
from its underlying cause.

## Authorization limit rejects {#limit-rejections}

Review HTTP 422 responses and the payment authorization rejection event.
Compare the attempted amount in cents with the effective authorization limit.
Check recent configuration changes and verify a known-valid amount after the
approved rollback. Preserve the trace ID and active configuration version.

## Payment timeout {#payment-timeout}

Locate client spans ending in timeout and compare them with Payment server
spans for the same trace IDs. Check whether the downstream dependency replied
before the caller deadline. Check the request rate and upstream error ratio
before adjusting timeout settings.
