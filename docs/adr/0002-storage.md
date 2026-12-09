# 0002. PostgreSQL for records, object storage for files

Status: accepted

## Context

There are two kinds of data: structured records (facts, applications, timelines,
document metadata) and files (PDF and DOCX documents). Both exist locally and on AWS.

## Decision

- **PostgreSQL** holds all records, through SQLAlchemy (async) with Alembic
  migrations. Flexible values (a fact's value, extra application fields) are JSONB
  columns rather than a separate document database.
- **Object storage** holds the files, behind a small `BlobStore` interface with two
  adapters: the local filesystem and S3. The database stores only a file's key,
  size, type and SHA-256.
- A document is a named thing with **versions**. Uploading again adds a version and
  never overwrites, so an application can point at exactly the version that was
  submitted, forever. A document that an application points at cannot be
  permanently deleted (it can be archived).
- Text is extracted from PDF, DOCX and plain text at upload time and stored with
  the version, so agents read text without parsing files.
- Lists use cursor pagination. POST requests accept an `Idempotency-Key`.

## Consequences

- One database to operate and back up, with real transactions and constraints.
- Files never pass through the database, and on AWS can be downloaded straight from
  S3 with short-lived links.
- Deleting a file and its record are two systems: a file is removed only after the
  database transaction commits, so a failure can leave an unused file behind, never
  a record without its file.
- Search is by filters and substring matching. Search by meaning would need
  embeddings (for example the pgvector extension) and is not built.

## Departures from the plan

- **Local S3 stand-in:** Versity S3 Gateway instead of MinIO, in both the Compose
  stack and the integration tests. It is a single small container, and the storage
  adapter only needs a handful of S3 calls.
- **Uploads are read into memory** rather than streamed to storage, with a 20 MiB
  limit enforced while reading. Resumes are small; streaming can be added inside
  the adapter without changing callers.
