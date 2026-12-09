# 0004. Agents use REST or MCP, over the same services

Status: accepted

## Context

The system exists to be used by agents. Agent frameworks differ: some call HTTP
APIs described by OpenAPI, some speak the Model Context Protocol (MCP), some can
only launch a local program.

## Decision

Offer three doors into the same services:

1. A **REST API** under `/v1`, described by OpenAPI.
2. **MCP over streamable HTTP** at `/mcp`, served by the same process and behind the
   same API keys. It is stateless (no sessions), so any copy of the service can
   answer any request.
3. **MCP over stdio** (`jobkb mcp`), for clients that launch a local program. It
   acts as the one key in `JOBKB_API_KEY`, checked again on every call.

On top of that:

- `GET /v1/context` (and the `get_context` tool) returns the user's profile,
  primary documents with their text, facts and recent applications in one call,
  because that is what an agent needs first.
- MCP tools are written for a model to read: few of them, named after tasks, with
  descriptions that say when to use them. Errors come back as text with the same
  stable codes as the REST API.
- **MCP tools cannot delete anything.** An agent can add and correct; removing data
  is a deliberate act through the REST API.

## Consequences

- One set of rules, three ways in. A new capability is written once in a service.
- Running MCP inside the API process means there is nothing extra to deploy, and a
  crash or overload affects both. That is acceptable at this size.
- Agents can still do harm with `write` (overwrite a fact, record nonsense). Old
  document versions and the audit log make that recoverable and traceable, not
  impossible.

## Departures from the plan

- The Python package is `jobkb.mcp_server`, not `jobkb.mcp`, so that it does not
  shadow the MCP SDK's own `mcp` package.
- MCP tools have no idempotency key. Retries are made safe differently:
  `record_application` refuses a duplicate of an open application, and a status
  change to the current status is refused as `status_unchanged`.
- Checking the `Host` and `Origin` headers of MCP requests is off unless
  `JOBKB_MCP_ALLOWED_HOSTS` or `JOBKB_MCP_ALLOWED_ORIGINS` is set. Every request
  needs an API key regardless; the check is extra protection for deployments with
  a known host name.
