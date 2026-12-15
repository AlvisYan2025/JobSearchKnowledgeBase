# Decision records

Short notes on the decisions that shaped this system: what was decided, why, and
what it costs. Each also lists where the implementation departed from the original
plan. Add a new numbered file when a decision is made or reversed; do not rewrite
old ones.

| # | Decision |
| --- | --- |
| [0001](0001-modular-monolith.md) | One deployable service, split into domain modules with ports and adapters |
| [0002](0002-storage.md) | PostgreSQL for records, object storage for files |
| [0003](0003-api-keys-and-scopes.md) | Per-user API keys with scopes; sensitive facts are redacted, not hidden |
| [0004](0004-agent-access.md) | Agents use REST or MCP, both thin layers over the same services |
| [0005](0005-aws-deployment.md) | AWS on ECS Fargate, RDS and S3, described in Terraform, deployed by hand-started workflow |
| [0006](0006-read-only-dashboard.md) | A read-only web dashboard in the same service, signed in with an API key |
| [0007](0007-agent-notes.md) | Separate records for an application assessment and a user-defined interview profile |
