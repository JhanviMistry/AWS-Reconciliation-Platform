# ADR 0004: Asynchronous file intake instead of a synchronous upload API

**Status:** Accepted
**Date:** 2026-11-09

## Context

Operations teams deliver batch files, sometimes large, sometimes twice, often from automated jobs. Validation time grows with file size. The business requirement is that no record is silently lost or double-counted, not that the uploader sees results instantly.

## Decision

Uploaders **drop files into S3**. Processing happens **asynchronously** through the queue. Results are visible through the exceptions API rather than in the upload response.

## Options considered

**Synchronous upload API** (client sends the file to an endpoint and waits for the validation result). Gives immediate feedback. But the API layer has request payload and timeout limits (API Gateway caps payloads at 10 MB and integration time at around 30 seconds), so large files would fail for reasons unrelated to data quality. It also couples the uploader to processing time and makes retries the client's problem.

**Asynchronous drop-and-process.** The uploader's job ends when the file is stored. Retries, deduplication and failure handling belong to the platform. File size is bounded by S3, not by an API timeout.

## Consequences

**Good**
- Uploaders are decoupled from processing time and failures.
- Redelivered or re-uploaded files are handled by the platform's idempotency, not by client logic.
- Natural fit for automated batch feeds.

**Trade-offs**
- No immediate pass/fail response to the uploader. A rejected file shows up as a DLQ alarm, and row-level problems show up as exceptions.
- Operators need the alerting and the exceptions API to know what happened.

## Revisit when

Users need instant feedback on small interactive uploads. A hybrid would work: keep S3 as the intake path, and add a status endpoint or notification for file-level outcomes.
