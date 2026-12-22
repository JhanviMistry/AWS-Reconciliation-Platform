# ADR 0002: Put an SQS queue between S3 and the processor

**Status:** Accepted
**Date:** 2026-11-09

## Context

New files arrive in S3 as events. Something must trigger processing, retry failures sensibly, and stop a permanently bad file from retrying forever. File arrivals are bursty, and the processor writes to DynamoDB, so uncontrolled concurrency is a risk.

## Decision

Route S3 `ObjectCreated` events (filtered to `incoming/*.csv`) into an **SQS queue**, with a **dead-letter queue** after 3 receives. A Lambda event source mapping consumes the queue in batches of 5 with partial batch failure reporting.

## Options considered

**S3 directly triggering Lambda.** Simplest. But retry behaviour is asynchronous-invoke behaviour with less control over timing, and there is no buffer between a burst of uploads and the function.

**S3 to EventBridge, then a rule to Lambda.** Strong for routing and fan-out to several consumers. Here there is one consumer, so the routing power is unused. It also does not give queue-style buffering or batching.

**S3 to SQS to Lambda.** A durable buffer, explicit retry control through the visibility timeout and `maxReceiveCount`, a dead-letter queue to inspect failures, batching, and a natural place to cap concurrency.

## Consequences

**Good**
- Poison files end up in a DLQ that raises an alarm, instead of retrying forever.
- Partial batch responses mean one bad file does not force good files in the same batch to be retried.
- Bursts are smoothed by the queue.

**Trade-offs**
- SQS standard queues deliver at least once, so the processor must be idempotent (see the idempotency design in the README).
- Retries are slow by design: the 180-second visibility timeout means a failing file takes several minutes to reach the DLQ.
- One more resource to manage and monitor.

## Revisit when

Several independent consumers need the same file events. At that point EventBridge fan-out, or an SNS topic in front of per-consumer queues, becomes the better fit.
