# Load test & concurrency results

Baseline measurements for the Event-Driven Exception & Reconciliation Platform in `eu-west-2`. All test files and records are synthetic.

## Configuration tested

- **Region:** `eu-west-2`
- **Processor Lambda:** Python 3.12, `1024 MB` memory (up from `256 MB` sequential baseline), `30 s` timeout, `ThreadPoolExecutor` (`max_workers=16`) with per-thread `threading.local()` DynamoDB resources
- **SQS event source mapping:** `batch_size = 1` (one file per invocation), `ReportBatchItemFailures`, DLQ after 3 failed receives
- **DynamoDB:** On-demand billing (`transactions`, `exceptions`, `audit`)

## Measured runs

| Run | File / size | Result | Duration / metrics | Notes |
|---|---|---|---|---|
| Sequential baseline (prior) | Duplicate-only files | Pass | 54–61 rows/s | Read path only; 256 MB Lambda |
| Sequential baseline (prior) | 1,000-row new file | Timeout → retry | ~25–30 rows/s (inferred) | Timed out at 30 s (~900 rows); retry finished as duplicates; final state: 1,000 tx, 57 exceptions |
| Sequential baseline (prior) | 5,000-row new file | Timeout | — | Progress survived retries (1,508 rows persisted after two attempts) |
| Step 2 concurrent | `dupes.csv` (4 rows) | Pass | `909 ms` (`4.4 rows/s`), `127 MB` peak | `0` clean, `0` flagged, `3` duplicates, `1` conflict; cold start `378.61 ms` |
| Step 2 concurrent | `load_5000.csv` (5,000 new rows) | Timeout → DLQ | `30000.00 ms` × 3, `281–291 MB` peak | Hit 30 s ceiling on all 3 attempts; moved to `exception-platform-dlq` |

## Observability & failure verification

- **Alarming:** `exception-platform-processor-errors` transitioned `OK -> ALARM` on `2026-12-22 17:45:24 UTC` and delivered an SNS email alert.
- **Recovery:** After the queue drained and no errors occurred in the 300 s window, the alarm transitioned `ALARM -> OK` at `2026-12-22 18:05:24 UTC` with a recovery email.

## Takeaways & next ceiling fix

1. **Per-thread clients work, but 30 s is still the bottleneck** for a single-invocation 5,000-row new file at 1,024 MB / 16 workers.
2. **To pass 5,000-row files in one shot:** raise Lambda `timeout` (for example, `120 s`) and keep SQS `visibility_timeout_seconds` at least 6× that value, or chunk/stream large CSVs into smaller messages.
3. **Keep `batch_size = 1`:** isolates poison/timeout files so one bad upload cannot stall unrelated files.