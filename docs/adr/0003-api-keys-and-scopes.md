# 0003. Per-user API keys with scopes

Status: accepted

## Context

The callers are programs: agents and scripts acting for one user. The data is
personal, and some of it (identity numbers, salary history) should not be handed to
every agent. More users may be added later.

## Decision

- Callers authenticate with an **API key** that belongs to one user:
  `jkb_<prefix>_<secret>`. Only a hash of the key is stored; the key is shown once.
  Keys can expire and can be revoked, effective immediately.
- Each key has **scopes**: `read`, `write`, `sensitive`, `admin`. The intended use
  is one key per agent, with the least it needs.
- Scopes are checked **inside the services**, not in the HTTP layer, so the REST
  API and the MCP tools cannot disagree about what a key may do.
- A fact can be marked **sensitive**. Without the `sensitive` scope it still appears
  in lists, with `redacted: true` and no value; asking for it by name is refused
  with `insufficient_scope`.
- Every change and every read of personal content is written to an **audit log**
  in the same transaction, with the user, the key and the request ID.
- A resource of another user is reported as `not_found`, never as forbidden, so
  that IDs cannot be probed.

## Consequences

- Simple to use from any agent framework, and no external identity provider to run.
- A key is a bearer secret: whoever holds it can use it. It must travel over HTTPS
  and be stored like a password. Revocation and the audit log limit the damage of a
  leak; they do not prevent it.
- Redacting rather than hiding sensitive facts tells an agent that a value exists
  and that it should ask the user, instead of guessing or reporting it missing.
- There are no roles, organisations or sharing between users. If people, rather
  than programs, ever need to sign in, that calls for OAuth/OIDC in front of this.

## Departures from the plan

- The plan said sensitive facts would be left out of responses for keys without the
  scope. They are listed as redacted instead, for the reason given above; their
  values are still never returned.
