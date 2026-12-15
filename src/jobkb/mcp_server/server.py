"""The tools an agent sees.

Each tool is a few lines: open a unit of work, call the same service the REST API
calls, return plain JSON. Nothing is decided here that the services do not decide.

Agents cannot delete anything through these tools. Deleting facts, documents and
applications is left to the REST API, where it is a deliberate act by the user.
"""

import re
import uuid
from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from jobkb import __version__
from jobkb.core.pagination import MAX_PAGE_SIZE, PageParams
from jobkb.mcp_server.runtime import McpRuntime, ToolContext
from jobkb.modules.applications.models import ApplicationStatus, EventType, WorkMode
from jobkb.modules.applications.schemas import (
    ApplicationCreate,
    ApplicationDetailOut,
    ApplicationOut,
    ApplicationUpdate,
    AssessmentUpdate,
    DocumentRef,
    EventCreate,
    Timestamp,
)
from jobkb.modules.applications.service import ApplicationDetail
from jobkb.modules.context.schemas import (
    DEFAULT_MAX_DOCUMENT_CHARS,
    DEFAULT_RECENT_APPLICATIONS,
    MAX_DOCUMENT_CHARS,
    MAX_RECENT_APPLICATIONS,
)
from jobkb.modules.documents.models import DocumentKind, ExtractionStatus
from jobkb.modules.documents.schemas import DocumentOut
from jobkb.modules.documents.service import Upload
from jobkb.modules.facts.schemas import FactOut
from jobkb.modules.profile.schemas import AreaUpdate, ProfileUpdate

INSTRUCTIONS = """\
This is the personal knowledge base of one job seeker: their documents (resumes, cover \
letter templates), facts about them, and the history of their job applications.

How to use it:
- Call `get_context` first. It returns the user's profile, primary documents with \
their text, all facts and an overview of applications in one call.
- Treat what is stored here as the truth about the user. Never invent a fact. If a \
fact is missing, or is marked `redacted` (sensitive, and this key may not read it), \
ask the user.
- When you learn a lasting fact from the user, save it with `set_fact`.
- Record every application you submit with `record_application`, and attach the \
documents you sent so the exact versions are kept. Save a tailored cover letter \
with `save_text_document` first if you wrote one.
- Report progress on an application with `add_application_event`: a `status_change` \
moves it along; other types add notes, interviews and so on to its timeline.
- Save a match score, hiring steps and preparation with `set_application_assessment`. \
Omitted fields stay; `null` clears a field. `get_application` returns that assessment.
- Save interview readiness with `set_interview_readiness`, and one practice area \
(for example `dsa` or `system_design`) with `set_interview_area`. The first save of a \
key creates that area. `get_interview_profile` reads them. `get_context` includes the \
profile, not the per-application assessments.
- A failed call names an error code such as `not_found` or `insufficient_scope`, \
followed by an explanation of what to do. `insufficient_scope` means this key is not \
allowed to do that: tell the user rather than retrying.
"""

READ_ONLY = ToolAnnotations(read_only_hint=True)
ADDS_DATA = ToolAnnotations(read_only_hint=False, destructive_hint=False)
# Repeating the call with the same arguments leaves the same result.
REPLACES_DATA = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)

MAX_TEXT_DOCUMENT_CHARS = 1_000_000

_FILENAME_UNSAFE = re.compile(r"[^A-Za-z0-9]+")


def _dump(model: BaseModel) -> dict[str, Any]:
    result: dict[str, Any] = model.model_dump(mode="json")
    return result


def _detail(detail: ApplicationDetail) -> dict[str, Any]:
    return _dump(
        ApplicationDetailOut.from_parts(
            detail.application, detail.events, detail.documents, detail.assessment
        )
    )


def _given(**values: Any) -> dict[str, Any]:
    """Only the arguments the agent actually supplied."""
    return {name: value for name, value in values.items() if value is not None}


def _markdown_filename(title: str) -> str:
    stem = _FILENAME_UNSAFE.sub("-", title).strip("-").lower()[:80]
    return f"{stem or 'document'}.md"


def build_mcp_server(runtime: McpRuntime) -> MCPServer:
    server = MCPServer(
        "jobkb",
        title="Job Application Knowledge Base",
        instructions=INSTRUCTIONS,
        version=__version__,
    )

    # --- overview --------------------------------------------------------------

    @server.tool(
        title="Get the user's profile, documents, facts and applications", annotations=READ_ONLY
    )
    async def get_context(
        ctx: ToolContext,
        include_document_text: Annotated[
            bool, Field(description="Set to false for a lighter result without document text.")
        ] = True,
        max_document_chars: Annotated[
            int,
            Field(ge=1, le=MAX_DOCUMENT_CHARS, description="Cut each document's text here."),
        ] = DEFAULT_MAX_DOCUMENT_CHARS,
        recent_applications: Annotated[
            int,
            Field(ge=0, le=MAX_RECENT_APPLICATIONS, description="How many recent applications."),
        ] = DEFAULT_RECENT_APPLICATIONS,
    ) -> dict[str, Any]:
        """Start here. Returns who the user is, what this key may do, their primary
        documents (main resume, cover letter template) with text, every fact grouped
        by category, interview readiness and practice areas, and application counts
        plus the most recent applications. Per-application assessments are not included."""
        async with runtime.scope(ctx) as scope:
            return _dump(
                await scope.context.build(
                    include_document_text=include_document_text,
                    max_document_chars=max_document_chars,
                    recent_applications=recent_applications,
                )
            )

    # --- facts -----------------------------------------------------------------

    @server.tool(title="List facts about the user", annotations=READ_ONLY)
    async def list_facts(
        ctx: ToolContext,
        category: Annotated[
            str | None,
            Field(description="Only this category, e.g. 'contact' or 'work_authorization'."),
        ] = None,
    ) -> dict[str, Any]:
        """Facts are small, structured truths about the user: contact details, work
        authorization, salary expectations, skills, links. Sensitive facts appear
        with `redacted: true` and no value unless this key may read them."""
        async with runtime.scope(ctx) as scope:
            facts = await scope.facts.all_facts()
            wanted = category.strip().lower() if category else None
            items = [
                _dump(FactOut.from_fact(fact, reveal_sensitive=scope.facts.reveals_sensitive))
                for fact in facts
                if wanted is None or fact.category == wanted
            ]
            return {"facts": items, "count": len(items)}

    @server.tool(title="Get one fact", annotations=READ_ONLY)
    async def get_fact(
        ctx: ToolContext,
        category: Annotated[str, Field(description="The fact's category, e.g. 'contact'.")],
        key: Annotated[str, Field(description="The fact's key, e.g. 'email'.")],
    ) -> dict[str, Any]:
        """Fails with `not_found` if there is no such fact, and with
        `insufficient_scope` if it is sensitive and this key may not read sensitive
        facts (ask the user for the value instead)."""
        async with runtime.scope(ctx) as scope:
            fact = await scope.facts.get(category, key)
            return _dump(FactOut.from_fact(fact, reveal_sensitive=scope.facts.reveals_sensitive))

    @server.tool(title="Save a fact about the user", annotations=REPLACES_DATA)
    async def set_fact(
        ctx: ToolContext,
        category: Annotated[
            str,
            Field(description="Lower-case identifier grouping related facts, e.g. 'contact'."),
        ],
        key: Annotated[str, Field(description="Lower-case identifier, e.g. 'phone'.")],
        value: Annotated[
            Any,
            Field(description="Any JSON value: text, number, true/false, a list or an object."),
        ],
        description: Annotated[
            str | None,
            Field(max_length=1000, description="What the fact means or when to use it."),
        ] = None,
        sensitive: Annotated[
            bool | None,
            Field(
                description=(
                    "Mark as sensitive (e.g. government IDs, date of birth) so only keys "
                    "with the 'sensitive' scope can read it. Omit to keep the current setting."
                )
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Creates the fact, or replaces its value if it exists. Only save what the
        user stated or confirmed. Check existing categories and keys first (they are
        in `get_context`) and reuse them rather than inventing near-duplicates."""
        async with runtime.scope(ctx) as scope:
            fact, created = await scope.facts.put(
                category,
                key,
                value=value,
                sensitive=sensitive,
                description=description,
                description_given=description is not None,
            )
            return {
                "created": created,
                "fact": _dump(
                    FactOut.from_fact(fact, reveal_sensitive=scope.facts.reveals_sensitive)
                ),
            }

    # --- documents -------------------------------------------------------------

    @server.tool(title="List the user's documents", annotations=READ_ONLY)
    async def list_documents(
        ctx: ToolContext,
        kind: Annotated[DocumentKind | None, Field(description="Only this kind.")] = None,
        tag: Annotated[str | None, Field(description="Only documents with this tag.")] = None,
        query: Annotated[
            str | None, Field(max_length=200, description="Search titles and descriptions.")
        ] = None,
        include_archived: Annotated[
            bool, Field(description="Also list documents the user has archived.")
        ] = False,
        limit: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = 50,
        cursor: Annotated[
            str | None, Field(description="`next_cursor` from the previous call.")
        ] = None,
    ) -> dict[str, Any]:
        """Metadata only, newest first. Use `get_document_text` to read one. A document
        with `is_primary: true` is the user's default of its kind."""
        async with runtime.scope(ctx) as scope:
            views, next_cursor = await scope.documents.list_documents(
                PageParams(limit=limit, cursor=cursor),
                kind=kind,
                tag=tag,
                query=query,
                include_archived=include_archived,
            )
            return {
                "items": [
                    _dump(DocumentOut.from_parts(view.document, view.latest_version))
                    for view in views
                ],
                "next_cursor": next_cursor,
            }

    @server.tool(title="Read a document as text", annotations=READ_ONLY)
    async def get_document_text(
        ctx: ToolContext,
        document_id: uuid.UUID,
        version_number: Annotated[
            int | None, Field(ge=1, description="Defaults to the current version.")
        ] = None,
        max_chars: Annotated[
            int | None, Field(ge=1, description="Cut the text here. Defaults to all of it.")
        ] = None,
    ) -> dict[str, Any]:
        """The text extracted from the file (PDF, Word or plain text). `text` is null
        when `extraction_status` is not 'ok', e.g. for an image or a scanned PDF."""
        async with runtime.scope(ctx) as scope:
            view = await scope.documents.get_text(document_id, version_number)
            version = view.latest_version
            full_text = version.extracted_text
            text = full_text[:max_chars] if full_text and max_chars else full_text
            return {
                "document_id": str(view.document.id),
                "kind": view.document.kind,
                "title": view.document.title,
                "filename": version.filename,
                "version_number": version.version_number,
                "extraction_status": ExtractionStatus(version.extraction_status).value,
                "text": text,
                "char_count": len(full_text or ""),
                "truncated": len(text or "") < len(full_text or ""),
            }

    @server.tool(title="Get a temporary link to a document's original file", annotations=READ_ONLY)
    async def get_document_download_url(
        ctx: ToolContext,
        document_id: uuid.UUID,
        version_number: Annotated[
            int | None, Field(ge=1, description="Defaults to the current version.")
        ] = None,
    ) -> dict[str, Any]:
        """For when the file itself is needed, e.g. to upload a resume PDF to an
        application form. The link expires after `expires_in` seconds. Fails with
        `presigned_urls_unsupported` when file storage cannot issue links."""
        async with runtime.scope(ctx) as scope:
            url, expires_in = await scope.documents.download_url(document_id, version_number)
            return {"url": url, "expires_in": expires_in}

    @server.tool(title="Save text as a document", annotations=ADDS_DATA)
    async def save_text_document(
        ctx: ToolContext,
        content: Annotated[
            str,
            Field(
                min_length=1,
                max_length=MAX_TEXT_DOCUMENT_CHARS,
                description="The full text, as Markdown or plain text.",
            ),
        ],
        kind: Annotated[
            DocumentKind | None,
            Field(description="Required for a new document, e.g. 'cover_letter'."),
        ] = None,
        title: Annotated[
            str | None,
            Field(
                max_length=200,
                description="Required for a new document, e.g. 'Cover letter - Acme, Backend'.",
            ),
        ] = None,
        document_id: Annotated[
            uuid.UUID | None,
            Field(description="Give this to save a new version of an existing document."),
        ] = None,
        description: Annotated[str | None, Field(max_length=5000)] = None,
        tags: Annotated[list[str] | None, Field(max_length=20)] = None,
        notes: Annotated[
            str | None, Field(max_length=2000, description="What changed in this version.")
        ] = None,
    ) -> dict[str, Any]:
        """Stores text you wrote for the user, such as a tailored cover letter or
        answers to application questions, so it can be attached to an application
        and found again. Never replaces anything: earlier versions are kept."""
        async with runtime.scope(ctx) as scope:
            if document_id is not None:
                current = await scope.documents.get(document_id)
                upload = Upload(
                    filename=_markdown_filename(current.document.title),
                    content_type="text/markdown",
                    data=content.encode(),
                )
                view = await scope.documents.add_version(document_id, upload, notes=notes)
            else:
                if kind is None or not (title and title.strip()):
                    raise ToolError(
                        "validation_error: 'kind' and 'title' are required for a new document."
                    )
                upload = Upload(
                    filename=_markdown_filename(title),
                    content_type="text/markdown",
                    data=content.encode(),
                )
                view = await scope.documents.create(
                    kind=kind,
                    upload=upload,
                    title=title,
                    description=description,
                    tags=tags or (),
                    notes=notes,
                )
            return _dump(DocumentOut.from_parts(view.document, view.latest_version))

    # --- applications ----------------------------------------------------------

    @server.tool(title="Search the user's job applications", annotations=READ_ONLY)
    async def search_applications(
        ctx: ToolContext,
        status: Annotated[
            list[ApplicationStatus] | None,
            Field(description="Only applications in any of these statuses."),
        ] = None,
        open_only: Annotated[
            bool,
            Field(description="Only applications not yet accepted, rejected or withdrawn."),
        ] = False,
        company: Annotated[str | None, Field(description="Part of the company name.")] = None,
        query: Annotated[
            str | None,
            Field(
                max_length=200,
                description="Search company, role, location, notes and job description.",
            ),
        ] = None,
        applied_from: Annotated[
            Timestamp | None, Field(description="Applied on or after this date (ISO 8601).")
        ] = None,
        applied_to: Annotated[
            Timestamp | None, Field(description="Applied on or before this date (ISO 8601).")
        ] = None,
        limit: Annotated[int, Field(ge=1, le=MAX_PAGE_SIZE)] = 20,
        cursor: Annotated[
            str | None, Field(description="`next_cursor` from the previous call.")
        ] = None,
    ) -> dict[str, Any]:
        """Most recently recorded first. Check here before applying somewhere, so the
        user does not apply to the same role twice. Summaries only: use
        `get_application` for the job description, timeline and documents."""
        async with runtime.scope(ctx) as scope:
            applications, next_cursor = await scope.applications.list_applications(
                PageParams(limit=limit, cursor=cursor),
                statuses=status or (),
                open_only=open_only,
                company=company,
                query=query,
                applied_from=applied_from,
                applied_to=applied_to,
            )
            return {
                "items": [
                    _dump(ApplicationOut.model_validate(application))
                    for application in applications
                ],
                "next_cursor": next_cursor,
            }

    @server.tool(title="Get one application in full", annotations=READ_ONLY)
    async def get_application(ctx: ToolContext, application_id: uuid.UUID) -> dict[str, Any]:
        """Everything about one application: details, the job description as it was
        when recorded, the timeline (newest first), the documents submitted, and the
        current assessment when one has been saved."""
        async with runtime.scope(ctx) as scope:
            return _detail(await scope.applications.get(application_id))

    @server.tool(title="Record a job application", annotations=ADDS_DATA)
    async def record_application(
        ctx: ToolContext,
        company: Annotated[str, Field(description="The employer's name.")],
        role_title: Annotated[str, Field(description="The job title as posted.")],
        status: Annotated[
            ApplicationStatus,
            Field(description="'applied' once submitted; 'saved' for a role of interest."),
        ] = ApplicationStatus.APPLIED,
        applied_at: Annotated[
            Timestamp | None,
            Field(description="When it was submitted (ISO 8601). Defaults to now."),
        ] = None,
        posting_url: Annotated[str | None, Field(description="Link to the job posting.")] = None,
        job_description: Annotated[
            str | None,
            Field(description="The posting's text. Save it: postings get taken down."),
        ] = None,
        location: str | None = None,
        work_mode: WorkMode | None = None,
        employment_type: Annotated[
            str | None, Field(description="E.g. 'full_time', 'contract', 'internship'.")
        ] = None,
        source: Annotated[
            str | None,
            Field(description="Where the role was found, e.g. 'linkedin', 'referral'."),
        ] = None,
        external_id: Annotated[
            str | None, Field(description="The employer's job or requisition ID.")
        ] = None,
        notes: str | None = None,
        extra: Annotated[
            dict[str, Any] | None,
            Field(description="Other details, e.g. salary range, recruiter, referrer."),
        ] = None,
        documents: Annotated[
            list[DocumentRef] | None,
            Field(
                description=(
                    "The documents submitted, e.g. the resume and cover letter. Without a "
                    "version number the current version is recorded."
                )
            ),
        ] = None,
        allow_duplicate: Annotated[
            bool,
            Field(
                description=(
                    "Recording fails with `duplicate_application` if an open application "
                    "for the same company and role exists. Only set this if the user "
                    "really is applying again."
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        """Call this right after submitting an application (or to save a role the user
        is interested in). Returns the new application, including its `id`."""
        async with runtime.scope(ctx) as scope:
            payload = ApplicationCreate.model_validate(
                _given(
                    company=company,
                    role_title=role_title,
                    status=status,
                    applied_at=applied_at,
                    posting_url=posting_url,
                    job_description=job_description,
                    location=location,
                    work_mode=work_mode,
                    employment_type=employment_type,
                    source=source,
                    external_id=external_id,
                    notes=notes,
                    extra=extra,
                    documents=documents,
                    allow_duplicate=allow_duplicate,
                )
            )
            return _detail(await scope.applications.create(payload))

    @server.tool(title="Correct or add details on an application", annotations=REPLACES_DATA)
    async def update_application(
        ctx: ToolContext,
        application_id: uuid.UUID,
        changes: Annotated[
            dict[str, Any],
            Field(
                description=(
                    "Fields to change: company, role_title, location, work_mode, "
                    "employment_type, posting_url, source, external_id, job_description, "
                    "applied_at, notes, extra. A null value clears a field. Fields left "
                    "out stay as they are; 'extra' is replaced as a whole."
                )
            ),
        ],
    ) -> dict[str, Any]:
        """Does not change the status: use `add_application_event` with a
        `status_change` for that, so the timeline stays complete."""
        async with runtime.scope(ctx) as scope:
            patch = ApplicationUpdate.model_validate(changes)
            return _detail(await scope.applications.update(application_id, patch))

    @server.tool(
        title="Add to an application's timeline or change its status", annotations=ADDS_DATA
    )
    async def add_application_event(
        ctx: ToolContext,
        application_id: uuid.UUID,
        type: Annotated[
            EventType,
            Field(description="'status_change' moves the application; the others add an entry."),
        ],
        status: Annotated[
            ApplicationStatus | None,
            Field(description="The new status. Required with, and only for, 'status_change'."),
        ] = None,
        title: Annotated[
            str | None, Field(description="A short label, e.g. 'Technical phone screen'.")
        ] = None,
        body: Annotated[str | None, Field(description="Details or notes.")] = None,
        occurred_at: Annotated[
            Timestamp | None,
            Field(description="When it happened or is scheduled (ISO 8601). Defaults to now."),
        ] = None,
        data: Annotated[
            dict[str, Any] | None,
            Field(description="Structured details, e.g. interviewer names or a meeting link."),
        ] = None,
        reopen: Annotated[
            bool,
            Field(
                description=(
                    "Needed to change the status of an application that is accepted, "
                    "rejected or withdrawn."
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        """Use for everything that happens after applying: a reply from a recruiter
        ('contact'), an 'interview' or 'assessment' (also when scheduled), a
        'follow_up', an 'offer', a 'note', and each 'status_change'. Returns the
        updated application."""
        async with runtime.scope(ctx) as scope:
            payload = EventCreate.model_validate(
                _given(
                    type=type,
                    status=status,
                    title=title,
                    body=body,
                    occurred_at=occurred_at,
                    data=data,
                    reopen=reopen,
                )
            )
            return _detail(await scope.applications.add_event(application_id, payload))

    @server.tool(title="Attach a submitted document to an application", annotations=REPLACES_DATA)
    async def attach_document(
        ctx: ToolContext,
        application_id: uuid.UUID,
        document_id: uuid.UUID,
        version_number: Annotated[
            int | None, Field(ge=1, description="Defaults to the document's current version.")
        ] = None,
    ) -> dict[str, Any]:
        """Records which version of a document was sent with an application. Attaching
        the same document again replaces the recorded version."""
        async with runtime.scope(ctx) as scope:
            ref = DocumentRef(document_id=document_id, version_number=version_number)
            return _detail(await scope.applications.link_document(application_id, ref))

    @server.tool(title="Save an assessment of one application", annotations=REPLACES_DATA)
    async def set_application_assessment(
        ctx: ToolContext,
        application_id: uuid.UUID,
        changes: Annotated[
            dict[str, Any],
            Field(
                description=(
                    "Fields to save: match_score (0-100), match_summary, hiring_steps "
                    "([{name, status, notes}]; status is upcoming, scheduled, done or skipped), "
                    "preparation ([{title, detail, priority, area}]; priority is high, medium "
                    "or low; area is an optional interview-area key), additional. "
                    "null clears a field. A list replaces that list. Fields left out stay."
                )
            ),
        ],
    ) -> dict[str, Any]:
        """Records a match score, hiring steps and preparation for one application.
        Does not change the application itself or its timeline."""
        async with runtime.scope(ctx) as scope:
            patch = AssessmentUpdate.model_validate(changes)
            return _detail(await scope.applications.save_assessment(application_id, patch))

    @server.tool(title="Read the interview profile", annotations=READ_ONLY)
    async def get_interview_profile(ctx: ToolContext) -> dict[str, Any]:
        """Overall readiness and every practice area this user has saved, in display order.
        Areas the user has not saved are not invented."""
        async with runtime.scope(ctx) as scope:
            return _dump(await scope.profile.get())

    @server.tool(title="Save overall interview readiness", annotations=REPLACES_DATA)
    async def set_interview_readiness(
        ctx: ToolContext,
        changes: Annotated[
            dict[str, Any],
            Field(
                description=(
                    "Fields to save: readiness (not_ready, developing, ready or strong), "
                    "readiness_summary, additional. null clears a field. Fields left out stay. "
                    "Practice areas are not changed here."
                )
            ),
        ],
    ) -> dict[str, Any]:
        """Updates the person-level view only."""
        async with runtime.scope(ctx) as scope:
            patch = ProfileUpdate.model_validate(changes)
            return _dump(await scope.profile.save_readiness(patch))

    @server.tool(title="Save one interview practice area", annotations=REPLACES_DATA)
    async def set_interview_area(
        ctx: ToolContext,
        key: Annotated[
            str,
            Field(
                description=(
                    "A slug such as dsa or system_design. The first save creates the area. "
                    "Stored in lower case."
                )
            ),
        ],
        changes: Annotated[
            dict[str, Any],
            Field(
                description=(
                    "Fields to save: label, readiness, summary, strengths, gaps, "
                    "practice ([{title, detail}]), position, additional. "
                    "null clears a field except label and position. A practice list replaces "
                    "that list. Fields left out stay, including every other area."
                )
            ),
        ],
    ) -> dict[str, Any]:
        """Creates the area when the key is new. Saving system design does not change DSA."""
        async with runtime.scope(ctx) as scope:
            patch = AreaUpdate.model_validate(changes)
            return _dump(await scope.profile.save_area(key, patch))

    return server
