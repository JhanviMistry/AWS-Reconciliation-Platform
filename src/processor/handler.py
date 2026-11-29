import csv
import hashlib
import json
import logging
import os
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from rules import validate_row

logger = logging.getLogger()
logger.setLevel(logging.INFO)

BOTO_CONFIG = Config(retries={"max_attempts": 8, "mode": "standard"})
s3 = boto3.client("s3", config=BOTO_CONFIG)  # clients are thread-safe; resources are not

TRANSACTIONS_TABLE = os.environ["TRANSACTIONS_TABLE"]
EXCEPTIONS_TABLE = os.environ["EXCEPTIONS_TABLE"]
WORKERS = int(os.environ.get("WORKERS", "16"))
BATCH = int(os.environ.get("BATCH", "500"))

REQUIRED_COLUMNS = {"transaction_id", "account_id", "amount", "currency", "booked_at"}
OUTCOME_TO_STAT = {
    "clean": "clean",
    "flagged": "flagged",
    "duplicate": "duplicates",
    "conflict": "conflicts",
}

_local = threading.local()


def tables():
    """DynamoDB resources are not thread-safe, so each thread builds its own."""
    if not hasattr(_local, "transactions"):
        resource = boto3.session.Session().resource("dynamodb", config=BOTO_CONFIG)
        _local.transactions = resource.Table(TRANSACTIONS_TABLE)
        _local.exceptions = resource.Table(EXCEPTIONS_TABLE)
    return _local.transactions, _local.exceptions


def now():
    return datetime.now(timezone.utc).isoformat()


def clean_row(row):
    return {k: (row.get(k) or "").strip() for k in sorted(REQUIRED_COLUMNS)}


def row_hash(row):
    return hashlib.sha256(json.dumps(clean_row(row), sort_keys=True).encode()).hexdigest()


def is_conditional_failure(err):
    return err.response["Error"]["Code"] == "ConditionalCheckFailedException"


def record_exception(record_id, rule, detail, source_key, row_number):
    """Idempotent: never overwrites an existing exception (and later, its review status)."""
    _, exceptions = tables()
    try:
        exceptions.put_item(
            Item={
                "record_id": record_id,
                "rule": rule,
                "detail": detail,
                "source_key": source_key,
                "row_number": row_number,
                "status": "open",
                "created_at": now(),
            },
            ConditionExpression="attribute_not_exists(record_id)",
        )
    except ClientError as err:
        if not is_conditional_failure(err):
            raise


def resolve_existing(existing, digest, record_id, key, row_number):
    """A transaction with this ID is already stored. Same content is a duplicate; different content is a conflict."""
    if existing["row_hash"] == digest:
        return "duplicate"
    record_exception(
        record_id, "conflicting_duplicate",
        "same transaction_id seen earlier with different content", key, row_number,
    )
    return "conflict"


def process_row(row, row_number, key):
    """Process one row and return its outcome: clean, flagged, duplicate or conflict."""
    transactions, _ = tables()
    tid = (row.get("transaction_id") or "").strip()
    record_id = tid or f"{key}#row{row_number}"
    issues = validate_row(row)
    digest = row_hash(row)

    if tid:
        existing = transactions.get_item(Key={"transaction_id": tid}).get("Item")
        if existing:
            return resolve_existing(existing, digest, record_id, key, row_number)

    # Exceptions are written BEFORE the transaction record. The transaction record
    # is the commit marker: if we crash in between, the retry redoes the (idempotent)
    # exception writes instead of mistaking the row for an already-handled duplicate.
    for rule, detail in issues:
        record_exception(record_id, rule, detail, key, row_number)

    if tid:
        try:
            transactions.put_item(
                Item={
                    "transaction_id": tid,
                    "row_hash": digest,
                    "status": "exception" if issues else "clean",
                    "source_key": key,
                    "row_number": row_number,
                    "ingested_at": now(),
                    "data": clean_row(row),
                },
                ConditionExpression="attribute_not_exists(transaction_id)",
            )
        except ClientError as err:
            if not is_conditional_failure(err):
                raise
            # Lost a race with another writer. Read what they stored (strongly
            # consistent) and compare, so a conflicting duplicate is not hidden.
            existing = transactions.get_item(
                Key={"transaction_id": tid}, ConsistentRead=True
            ).get("Item")
            return resolve_existing(existing, digest, record_id, key, row_number)

    return "flagged" if issues else "clean"


def process_file(bucket, key):
    started = time.monotonic()
    obj = s3.get_object(Bucket=bucket, Key=key)
    lines = (line.decode("utf-8") for line in obj["Body"].iter_lines())
    reader = csv.DictReader(lines)

    missing = REQUIRED_COLUMNS - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"{key}: missing columns {sorted(missing)}")

    stats = {"rows": 0, "clean": 0, "flagged": 0, "duplicates": 0, "conflicts": 0}
    seen = {}  # transaction_id -> content hash, for rows already handled in THIS file

    def tally(outcome):
        stats["rows"] += 1
        stats[OUTCOME_TO_STAT[outcome]] += 1

    pool = ThreadPoolExecutor(max_workers=WORKERS)
    try:
        pending = []
        for row_number, row in enumerate(reader, start=2):
            tid = (row.get("transaction_id") or "").strip()
            if tid:
                digest = row_hash(row)
                if tid in seen:
                    # Same ID earlier in this file: decide here so workers never race on it.
                    if seen[tid] == digest:
                        tally("duplicate")
                    else:
                        record_exception(
                            tid, "conflicting_duplicate",
                            "same transaction_id seen earlier with different content",
                            key, row_number,
                        )
                        tally("conflict")
                    continue
                seen[tid] = digest

            pending.append(pool.submit(process_row, row, row_number, key))
            if len(pending) >= BATCH:
                for future in pending:
                    tally(future.result())
                pending = []

        for future in pending:
            tally(future.result())
    except Exception:
        pool.shutdown(wait=False, cancel_futures=True)  # stop queued work; retry is idempotent
        raise
    finally:
        pool.shutdown(wait=True)

    elapsed = time.monotonic() - started
    logger.info(json.dumps({
        "event": "file_processed",
        "bucket": bucket,
        "key": key,
        **stats,
        "workers": WORKERS,
        "duration_ms": round(elapsed * 1000),
        "rows_per_sec": round(stats["rows"] / elapsed, 1) if elapsed else None,
    }))


def lambda_handler(event, context):
    failures = []

    for sqs_record in event["Records"]:
        message_id = sqs_record["messageId"]
        try:
            body = json.loads(sqs_record["body"])
            for s3_record in body.get("Records", []):
                bucket = s3_record["s3"]["bucket"]["name"]
                key = urllib.parse.unquote_plus(s3_record["s3"]["object"]["key"])
                process_file(bucket, key)
        except Exception:
            logger.exception(json.dumps({"event": "processing_failed", "message_id": message_id}))
            failures.append({"itemIdentifier": message_id})

    return {"batchItemFailures": failures}