+++
slug = "gateway-traffic"
version = 1
title = "Gateway traffic and errors"
service = "api-gateway"
tags = ["checkout", "traffic", "errors"]
+++
# Gateway traffic and errors

## Traffic surge {#traffic-surge}

Compare checkout request volume and latency with a similarly sized baseline
window. Check whether load increased across all dependencies and whether the
error ratio changed. Separate an increase in aggregate failures from an
increase in the percentage of failing requests.

## Bad gateway responses {#bad-gateway}

Inspect HTTP 502 logs and find the same trace in Tempo. Compare the Gateway
client and Order server spans, then look for Inventory or Payment errors
farther downstream. A Gateway 502 records the upstream failure as observed
by the caller.

## Invalid checkout {#validation-errors}

Look for HTTP 422 from request validation at the Gateway. Compare the request
schema and payload shape in an approved local reproduction. Failures at this
boundary can occur before any Order span is created.
