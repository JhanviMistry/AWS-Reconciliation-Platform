# ADR 0003: Run processing on Lambda instead of ECS Fargate

**Status:** Accepted
**Date:** 2026-11-09

## Context

Processing is triggered by file arrival, runs for seconds on typical files, and is idle most of the time. Cold-start latency does not matter because the intake path is asynchronous. The review API is also low-traffic and request-driven.

## Decision

Use **AWS Lambda (Python 3.12)** for both the file processor and the reviewer API.

## Options considered

**ECS Fargate.** Better for long-running work, large files, custom runtimes, or steady high throughput. Against it here: a container image and task definition to maintain, networking to configure, and either a continuously running service or a queue-polling worker with its own scaling logic.

**Lambda.** Pay per invocation, scale to zero, native SQS integration with batching and partial failure reporting, and minimal operational surface. Limits to respect: a 15-minute maximum duration and bounded memory.

## Consequences

**Good**
- No idle cost and no servers or clusters to run.
- The SQS event source mapping handles polling, scaling and batch semantics.
- Least-privilege IAM is simple: one role per function.

**Trade-offs**
- A single invocation processes a whole file, so very large files could approach the timeout. The processor currently streams the file line by line, which keeps memory flat, but duration still grows with file size.
- Cold starts add a few hundred milliseconds. Irrelevant for async processing, mildly noticeable on the review API.

## Revisit when

Files grow large enough to threaten the Lambda time limit, or sustained throughput makes per-invocation pricing more expensive than running containers. The first mitigation would be splitting large files into multiple messages, before moving compute.
