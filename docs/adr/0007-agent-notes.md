# 0007. Separate records for agent notes

Status: accepted

## Context

Agents produce two kinds of notes the application record was not shaped for: a
view of one job (a match score, the hiring steps, what to prepare) and a view of
the person (how ready they are to interview, and where they are strong or weak).
The application's `extra` object is a small catch-all that is replaced as a
whole, and a single strengths list cannot describe both a software engineer and
a product manager.

## Decision

Store each as its own record, written with the `write` scope through REST and MCP.

- One current assessment per application, in its own table so listing applications
  does not load the write-up. A save changes only the fields it sends. There is
  no history of earlier scores beyond the audit log.
- One interview profile per user. Practice areas are not a fixed list: the key
  (`dsa`, `system_design`, `product_sense`) is the definition, and the first save
  creates the area. Every area has the same fields, so the dashboard can render a
  profession it has not seen before. Saving one area leaves the others alone.
- `GET /v1/context` includes the profile and its areas. It does not include
  application assessments.
- The dashboard shows the assessment on the application page and the profile on
  its own page. It does not invent areas the user has not saved.
- Deleting an assessment or an area stays on the REST API. The MCP tools cannot
  delete.

## Consequences

- Two agents can write different parts of the same assessment without erasing
  each other, and an agent can record a practice area the user has not declared.
- A new kind of note that does not fit the fields goes in the bounded `additional`
  object, which does not need a migration.
- The profile grows one row per area. A person with many areas still has one
  profile to read.
