# Job Application Knowledge Base

A personal knowledge base and tool layer for job applications. It keeps the things
you need every time you apply, and hands them to an AI agent (or any program) on
request:

- **Documents**: resumes, cover letter templates, transcripts, with versions and
  extracted text. One document of each kind can be marked *primary*.
- **Facts**: small structured truths such as contact details, work authorization or
  salary expectations. Facts can be marked *sensitive*.
- **Applications**: where you applied, the status timeline, and exactly which
  version of which document you submitted.

Agents reach it in two ways, both behind the same API keys: a **REST API** and an
**MCP server** (Model Context Protocol) with ready-made tools.

```mermaid
flowchart LR
    agent([AI agent]) -->|MCP tools| api
    client([Scripts, other apps]) -->|REST| api
    subgraph service [One service]
        api[API layer<br/>auth, scopes, audit] --> modules[documents · facts · applications]
    end
    modules --> pg[(PostgreSQL<br/>records)]
    modules --> blob[(Object storage<br/>files)]
```

It runs the same way on a laptop (Docker Compose) and on AWS (ECS Fargate, RDS,
S3). It is built for one user today, but every record is scoped to a user, so more
can be added without redesign.

## Quick start

You need [Docker](https://docs.docker.com/get-docker/). Nothing else has to be installed.

```sh
make up                                  # build and start the API, Postgres and a local S3 stand-in
make bootstrap email=you@example.com     # create your user and an API key with every scope
```

`bootstrap` prints the key once. Keep it somewhere safe (a password manager), then try it:

```sh
export JOBKB_KEY='jkb_...'               # the key that was printed
export JOBKB_URL=http://127.0.0.1:8000

# Upload your resume and make it the primary one
curl -sS "$JOBKB_URL/v1/documents" -H "Authorization: Bearer $JOBKB_KEY" \
  -F file=@/path/to/resume.pdf -F kind=resume -F primary=true

# Save some facts
curl -sS -X PUT "$JOBKB_URL/v1/facts/contact/email" -H "Authorization: Bearer $JOBKB_KEY" \
  -H 'Content-Type: application/json' -d '{"value": "you@example.com"}'
curl -sS -X PUT "$JOBKB_URL/v1/facts/work_authorization/status" -H "Authorization: Bearer $JOBKB_KEY" \
  -H 'Content-Type: application/json' -d '{"value": "Citizen, no sponsorship needed"}'

# Record an application
curl -sS "$JOBKB_URL/v1/applications" -H "Authorization: Bearer $JOBKB_KEY" \
  -H 'Content-Type: application/json' \
  -d '{"company": "Acme Corp", "role_title": "Backend Engineer", "posting_url": "https://example.com/jobs/1"}'

# Everything an agent needs to get started, in one call
curl -sS "$JOBKB_URL/v1/context" -H "Authorization: Bearer $JOBKB_KEY"
```

Interactive API documentation is at <http://127.0.0.1:8000/docs>. `make down` stops
the stack; your data stays in Docker volumes until you remove them.

## Dashboard

Open <http://127.0.0.1:8000/app> and paste the API key. The page shows that user's
documents (with their text and a download of the original file), facts,
applications (including an agent's assessment, when one is saved), what is
coming up on open applications, and the interview profile. A key without the `sensitive` scope still lists sensitive facts, but
with the value hidden.

The dashboard is read-only. Adding and changing records stays on the API and the
MCP tools. The key is stored in an `HttpOnly` cookie that is only sent to `/app`,
so it is not available to page scripts and it is not sent to `/v1` or `/mcp`.

## Connecting an agent

Give each agent **its own key** with only the scopes it needs, so that you can see
what it did in the audit log and revoke it without affecting anything else:

```sh
docker compose exec api jobkb create-key --email you@example.com --name my-agent --scopes read,write
```

| Scope | Allows |
| --- | --- |
| `read` | Read documents, facts and applications |
| `write` | Create and change them |
| `sensitive` | See and change facts marked sensitive. Without it they are listed as `redacted`, so the agent knows to ask you |
| `admin` | Manage API keys and read the audit log. Not for agents |

### MCP over HTTP (recommended)

The API serves MCP at `/mcp` (streamable HTTP). In an MCP client's configuration:

```json
{
  "mcpServers": {
    "jobkb": {
      "url": "http://127.0.0.1:8000/mcp",
      "headers": { "Authorization": "Bearer jkb_..." }
    }
  }
}
```

### MCP over stdio

For clients that only launch local programs. The process talks to the database and
file storage directly, so it needs the same settings as the API (put them in `.env`,
see `.env.example`; for the Docker stack that includes the S3 block):

```json
{
  "mcpServers": {
    "jobkb": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/this/repository", "jobkb", "mcp"],
      "env": { "JOBKB_API_KEY": "jkb_..." }
    }
  }
}
```

### Tools

| Tool | What it does |
| --- | --- |
| `get_context` | Profile, primary documents (with text), facts, interview readiness and recent applications in one call |
| `list_facts`, `get_fact` | Read facts; sensitive ones are redacted without the `sensitive` scope |
| `set_fact` | Save or replace a fact |
| `list_documents`, `get_document_text` | Find documents and read them as text |
| `get_document_download_url` | A short-lived link to the original file |
| `save_text_document` | Save text (for example a tailored cover letter) as a document or a new version |
| `search_applications`, `get_application` | Look through the application history, including a saved assessment |
| `record_application` | Record a new application, refusing obvious duplicates |
| `update_application`, `add_application_event` | Correct details, add notes and interviews, change the status |
| `set_application_assessment` | Save a match score, hiring steps and preparation for one application |
| `attach_document` | Pin the document version that was submitted |
| `get_interview_profile` | Read overall readiness and the practice areas this user has saved |
| `set_interview_readiness` | Save the person-level readiness |
| `set_interview_area` | Create or update one practice area, such as `dsa` or `system_design` |

Tools cannot delete anything. Deleting is done through the REST API.

## REST API

All endpoints are under `/v1` and need `Authorization: Bearer <key>` (or `X-API-Key`).

| Area | Endpoints |
| --- | --- |
| Identity | `GET /v1/me` · `GET, POST /v1/api-keys` · `DELETE /v1/api-keys/{id}` |
| Agent start | `GET /v1/context` |
| Documents | `GET, POST /v1/documents` · `GET, PATCH, DELETE /v1/documents/{id}` · `GET, POST …/versions` · `GET …/text` · `GET …/download` · `GET …/download-url` |
| Facts | `GET, PUT /v1/facts` · `GET /v1/facts/categories` · `GET, PUT, DELETE /v1/facts/{category}/{key}` |
| Applications | `GET, POST /v1/applications` · `GET /v1/applications/stats` · `GET, PATCH, DELETE /v1/applications/{id}` · `GET, POST …/events` · `PUT, DELETE …/assessment` · `PUT …/documents` · `DELETE …/documents/{document_id}` |
| Interview profile | `GET, PUT /v1/profile/interview` · `PUT, DELETE /v1/profile/interview/areas/{key}` |
| Audit | `GET /v1/audit-events` |
| Health | `GET /healthz` (process is up) · `GET /readyz` (database and storage reachable) |

Conventions, the same everywhere:

- **Errors** are [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457) problem
  documents with a stable machine-readable `code`, e.g. `not_found`,
  `insufficient_scope`, `duplicate_application`.
- **Lists** return `{"items": [...], "next_cursor": ...}`; pass the cursor back as
  `?cursor=` for the next page.
- **Retries**: send an `Idempotency-Key` header with a POST and a repeated request
  returns the first response instead of creating a second record.
- **Tracing**: every response carries `X-Request-ID`, which also appears in the logs
  and the audit log.
- **Audit**: every change, and every read of facts, document contents,
  application details or the full context, is recorded with the key that made it.

## Development

You need [uv](https://docs.astral.sh/uv/) and Docker (integration tests start
Postgres and an S3-compatible store in containers).

```sh
make install          # create .venv with all dependencies
make check            # lint, type check and all tests: what CI runs
make test-unit        # fast tests that need no Docker
make run              # API on the host with auto-reload (needs `docker compose up -d postgres`; copy .env.example to .env)
make migration m="add widgets"   # generate a database migration from model changes
make infra-check      # validate and test the Terraform code (no AWS account needed)
make help             # everything else
```

To smoke-test a running stack, local or deployed (it creates a few clearly named
synthetic records and removes them again):

```sh
JOBKB_E2E_BASE_URL=http://127.0.0.1:8000 JOBKB_E2E_API_KEY='jkb_...' make smoke
```

### Layout

```
src/jobkb/
  main.py, cli.py, config.py   application factory, `jobkb` command, settings
  core/                        database, security, errors, pagination, idempotency, logging
  modules/<name>/              one folder per domain: identity, documents, facts,
                               applications, context, audit. Each has models, schemas,
                               repository, service and router
  adapters/blob/               file storage behind one interface: local filesystem or S3
  mcp_server/                  MCP tools over the same services as the REST API
migrations/                    Alembic database migrations
tests/                         unit, integration (real Postgres and S3 API) and e2e smoke tests
infra/terraform/               AWS infrastructure
docs/adr/                      why things are the way they are
```

Business rules, including permission checks, live in the `service` of each module.
The REST routers and the MCP tools are thin layers over those services, which is
why both behave identically.

### Configuration

Everything is set through `JOBKB_*` environment variables; `.env.example` lists
them with explanations. The ones that matter most:

| Variable | Meaning |
| --- | --- |
| `JOBKB_ENV` | `local`, `test`, `dev` or `prod` |
| `JOBKB_DB_HOST`, `_PORT`, `_NAME`, `_USER`, `_PASSWORD` (or `JOBKB_DATABASE_URL`) | PostgreSQL connection |
| `JOBKB_BLOB_BACKEND` | `filesystem` (files under `JOBKB_BLOB_FS_ROOT`) or `s3` |
| `JOBKB_S3_BUCKET`, `JOBKB_S3_REGION`, `JOBKB_S3_ENDPOINT_URL` | Bucket; the endpoint only for S3-compatible servers |
| `JOBKB_MAX_UPLOAD_BYTES` | Upload limit, 20 MiB by default |
| `JOBKB_MCP_ENABLED`, `JOBKB_MCP_ALLOWED_HOSTS` | Switch the MCP endpoint off, or restrict the host names it answers to |
| `JOBKB_DOCS_ENABLED` | Serve `/docs`; off in production |

## Deploying to AWS

Terraform for ECS Fargate, RDS PostgreSQL, S3 and Secrets Manager, and a manually
started GitHub Actions deploy workflow, are in
[`infra/terraform`](infra/terraform/README.md), with step-by-step instructions.

**It has been validated and tested offline but not yet applied to a real AWS
account**, so expect to make small fixes on the first deployment.

## Your data

- This repository is meant to be public. **Never commit real resumes, facts,
  application history or API keys.** `.gitignore` excludes `.env`, `/data`, `/var`
  and `/private`; tests use synthetic data only.
- Locally, records live in the `postgres-data` Docker volume and files in
  `objectstore-data`. `docker compose down -v` deletes both. Back up with
  `docker compose exec postgres pg_dump -U jobkb jobkb` plus a copy of the files.
- API keys are stored only as hashes. A lost key cannot be recovered: create a new
  one and revoke the old one.
- The local stack listens on `127.0.0.1` only and uses throwaway credentials. Do not
  expose it to a network as it is.

## Not there yet

- The dashboard at `/app` only displays records. Uploading and editing stay on the API.
- No search by meaning (embeddings); applications are searched by text and filters.
- Scanned PDFs are stored but yield no text (no OCR).
- Uploads are held in memory, hence the 20 MiB limit.
- No metrics or distributed tracing beyond structured logs with request IDs.
- Adding a second user is done with the `jobkb` command; there is no sign-up.

## Decisions

Short records of the main design decisions, and of where the implementation
departed from the original plan, are in [`docs/adr`](docs/adr/README.md).
