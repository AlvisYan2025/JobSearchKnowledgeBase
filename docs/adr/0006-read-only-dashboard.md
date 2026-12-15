# 0006. A read-only dashboard in the same service

Status: accepted

## Context

The knowledge base was an API and a set of agent tools. A person still needs to
see their own documents, facts, and applications without writing a request by
hand. There is no password or session store: a caller is an API key.

## Decision

Serve a small set of server-rendered pages at `/app`, in the same process as the
API.

- The user pastes an API key once. It is stored in an `HttpOnly`, `SameSite=Lax`
  cookie whose path is `/app`, so the browser sends it only to these pages. In
  production the cookie is also `Secure`.
- Every page resolves that cookie through `IdentityService.authenticate`, the same
  check the API uses, and then calls the existing services. Isolation, scopes,
  redaction of sensitive facts, and the audit log are unchanged.
- The pages only display records. Creating, editing, and deleting stay on the API
  and the MCP tools.
- A key without the `read` scope is refused at sign-in. A revoked or expired key
  is sent back to the form and the cookie is cleared.

## Consequences

- Nothing new to deploy, and no second copy of the business rules.
- The cookie is the API key. Anyone who can read the browser's cookies for this
  site can use it until the key is revoked. Page scripts cannot read it, and it
  is not attached to API or MCP requests.
- There is no account screen for listing every user. A key sees only its own user.
