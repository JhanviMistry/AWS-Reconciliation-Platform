# ADR 0005: Authenticate the review API with IAM (SigV4)

**Status:** Accepted
**Date:** 2026-11-09

## Context

Every review decision must be attributable to a specific, verified person or system. The audit trail is only as trustworthy as the identity recorded in it. Reviewers are internal users.

## Decision

Expose the review API through an **API Gateway HTTP API** with **`AWS_IAM` authorization on every route**. The reviewer Lambda records the caller's identity from `requestContext.authorizer.iam.userArn`, never from the request body.

## Options considered

**Cognito user pool with JWT authorizer.** Better for external or human-facing users, with sign-in flows, groups and MFA. More moving parts than an internal review API needs today.

**API keys.** Identify an application, not a person, and are not designed as a security boundary. Unsuitable for attributing decisions.

**Custom Lambda authorizer.** Flexible, but adds code to maintain and secure.

**IAM auth.** No extra service. Requests are signed with AWS credentials, and API Gateway verifies the signature before invoking anything. The verified principal ARN is passed to the backend.

## Consequences

**Good**
- Unsigned or invalid requests are rejected with `403` before any code runs.
- The audit trail records an identity the caller cannot spoof.
- No credentials or tokens to store in the application.

**Trade-offs**
- Callers need AWS credentials, which suits internal users but not the general public.
- Any principal allowed to invoke the API can review. There is no separation between, for example, junior and senior reviewers or approval limits yet.

## Revisit when

Reviewers are not AWS users, or role-based permissions are needed (for example, approval limits by amount). At that point, move to Cognito with group claims, or tighten IAM policies per route.
