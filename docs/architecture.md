# Architecture

Two views of the system, following the C4 model: system context (who uses it and what it talks to) and containers (the deployable pieces inside it).

> **Synthetic data only:** All sample records, metrics, and scenarios are synthetic. No proprietary data, schemas, or employer systems are represented.

## Level 1: System context

```mermaid
flowchart TB
    uploader["Uploader<br/>Submits transaction CSV files"]
    reviewer["Reviewer<br/>Approves or rejects flagged items"]
    operator["Operator<br/>Receives operational alerts"]

    platform["<b>Exception and Reconciliation Platform</b><br/>Validates transaction files, flags exceptions,<br/>records reviewer decisions with an audit trail"]

    email["Email<br/>Alert delivery"]
    bedrock["Amazon Bedrock<br/>Advisory exception summaries (optional)"]

    uploader -->|Uploads CSV files| platform
    reviewer -->|Lists and reviews exceptions via API| platform
    platform -->|Sends alerts| email
    email -->|Notifies| operator
    platform -.->|Advisory summaries, off critical path| bedrock
```

## Level 2: Containers

```mermaid
flowchart TB
    uploader["Uploader"]
    reviewer["Reviewer"]
    operator["Operator"]

    subgraph aws["AWS account (eu-west-2)"]
        subgraph intake["Intake"]
            s3["<b>S3 bucket</b><br/>[Storage]<br/>incoming/*.csv<br/>private, SSE-S3"]
            q["<b>Upload queue</b><br/>[SQS]<br/>visibility timeout 180s"]
            dlq["<b>Dead-letter queue</b><br/>[SQS]<br/>after 3 failed receives"]
            proc["<b>Processor</b><br/>[Lambda, Python 3.12]<br/>validate, deduplicate,<br/>16 worker threads"]
        end

        subgraph state["State"]
            tx[("<b>transactions</b><br/>[DynamoDB]")]
            ex[("<b>exceptions</b><br/>[DynamoDB]<br/>Streams: INSERT NEW_IMAGE")]
            au[("<b>audit</b><br/>[DynamoDB]<br/>append-only")]
        end

        subgraph review["Review"]
            api["<b>HTTP API</b><br/>[API Gateway]<br/>IAM auth, throttled"]
            rev["<b>Reviewer</b><br/>[Lambda, Python 3.12]<br/>list, review, audit"]
        end

        subgraph assist["Reviewer assist (optional)"]
            exp["<b>Explainer</b><br/>[Lambda, Python 3.12]<br/>advisory ai_summary<br/>fail-open"]
        end

        subgraph ops["Operations"]
            cw["<b>Alarms</b><br/>[CloudWatch]"]
            sns["<b>Alert topic</b><br/>[SNS]"]
        end
    end

    bedrock["Amazon Bedrock<br/>[LLM, eu-west-2]<br/>nvidia.nemotron-nano-3-30b"]

    uploader -->|PUT CSV| s3
    s3 -->|ObjectCreated event| q
    q -->|one file per invocation<br/>partial batch failure| proc
    q -.->|poison messages| dlq
    proc -->|conditional writes| tx
    proc -->|conditional writes| ex

    reviewer -->|SigV4-signed HTTPS| api
    api --> rev
    rev -->|read, status update| ex
    rev -->|atomic transaction| au

    ex -.->|INSERT stream event| exp
    exp -.->|converse API| bedrock
    exp -.->|ai_summary update| ex

    dlq -.->|depth metric| cw
    q -.->|age metric| cw
    proc -.->|error metric| cw
    rev -.->|error metric| cw
    exp -.->|error metric| cw
    cw --> sns
    sns -->|email| operator
```

## Key flows

**Ingestion.** An uploader drops a CSV in `incoming/`. S3 emits an event to the upload queue. The processor is invoked one file per message, validates rows, and writes clean rows to `transactions` and violations to `exceptions` using conditional writes and per-thread DynamoDB resources so redelivery, re-uploads, and intra-file duplicates are safe. A file that fails entirely (for example, missing required columns) is retried and, after three attempts, moved to the dead-letter queue, which raises a CloudWatch alarm.

**Review.** A reviewer sends a SigV4-signed request to the HTTP API. API Gateway verifies the caller's AWS identity and passes it to the reviewer Lambda. A decision updates the exception and appends an audit event in one DynamoDB transaction (`TransactWriteItems`). Both succeed or neither does, and a second decision on the same exception returns `409`.

**Advisory AI summary (optional / off critical path).** When enabled (`enable_ai_summaries = true`), `INSERT`-only DynamoDB Streams on `exceptions` invoke the explainer Lambda. It requests a short, advisory explanation from Bedrock without modifying `status`, fails open on errors or throttling, and writes `ai_summary` only if absent.

## Trust boundaries

- The S3 bucket and SQS queues are private. Only the processor role can read from `incoming/` and the upload queue.
- The only public entry point is the HTTP API, and every route requires AWS IAM (`SigV4`) authentication plus rate limiting.
- The reviewer role cannot access S3 or SQS, and the processor role cannot write to the audit table.
- The explainer role is isolated to `exceptions` stream reads, `ai_summary` updates on `exceptions`, and Bedrock invocation; it cannot approve or reject exceptions.
- Raw CSV cell values passed to Bedrock are treated as untrusted data (length-capped, no tools, advisory-only output).