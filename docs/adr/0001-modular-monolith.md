# 0001. One service, split into domain modules

Status: accepted

## Context

The system serves one user today and should be able to grow to more users and more
kinds of data. It must run on a laptop and on AWS, and be understandable by one
person.

## Decision

Build a **modular monolith**: one FastAPI service and one container image.

- Each domain (`identity`, `documents`, `facts`, `applications`, `context`, `audit`)
  is a folder under `src/jobkb/modules` with the same five parts: `models`
  (tables), `schemas` (API shapes), `repository` (queries), `service` (rules) and
  `router` (HTTP).
- Rules live in services, including permission checks. Routers and MCP tools only
  translate to and from the outside world.
- Things outside the process that differ between environments sit behind an
  interface with one adapter per environment (ports and adapters). Today that is
  file storage: local filesystem or S3.
- Every table of user data carries a `user_id` and every query filters on it, so
  data from different users cannot mix. Tests check this for each module.
- Configuration comes only from environment variables, so the same image runs
  everywhere.

## Consequences

- One thing to build, test, deploy and debug. A request is one database
  transaction, which is what makes the audit log trustworthy: an action and its
  audit record are saved together or not at all.
- Scaling is by running more copies of the service; it holds no state between
  requests.
- If one module ever needs to become its own service, its service class is the
  seam to cut along. Until there is a reason, that cost is not paid.
- Modules may call each other's services (applications reference documents). That
  coupling is deliberate and visible in imports, but nothing enforces its direction.

## Departures from the plan

- OpenTelemetry tracing hooks were planned and are not implemented. Logs are
  structured JSON with a request ID, which is enough to follow a request through
  one service.
