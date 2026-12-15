from sqlalchemy.ext.asyncio import AsyncSession

from jobkb.core.db import utcnow
from jobkb.core.pagination import PageParams
from jobkb.core.security import Principal, Scope
from jobkb.modules.applications.schemas import ApplicationOut, ApplicationStatsOut
from jobkb.modules.applications.service import ApplicationService
from jobkb.modules.audit.service import AuditLog
from jobkb.modules.context.schemas import (
    ContextApplicationsOut,
    ContextDocumentOut,
    ContextFactOut,
    ContextOut,
)
from jobkb.modules.documents.models import DocumentKind, ExtractionStatus
from jobkb.modules.documents.service import DocumentService, DocumentView
from jobkb.modules.facts.service import FactService
from jobkb.modules.identity.schemas import UserOut
from jobkb.modules.identity.service import IdentityService
from jobkb.modules.profile.service import ProfileService


class ContextService:
    """Composes the other modules' services, so their access rules apply unchanged:
    sensitive facts are redacted here exactly as they are everywhere else."""

    def __init__(
        self,
        session: AsyncSession,
        principal: Principal,
        *,
        documents: DocumentService,
        facts: FactService,
        applications: ApplicationService,
    ) -> None:
        self._principal = principal
        self._identity = IdentityService(session)
        self._documents = documents
        self._facts = facts
        self._applications = applications
        self._profile = ProfileService(session, principal)
        self._audit = AuditLog.for_principal(session, principal)

    async def build(
        self,
        *,
        include_document_text: bool,
        max_document_chars: int,
        recent_applications: int,
    ) -> ContextOut:
        self._principal.require(Scope.READ)

        user = await self._identity.get_user(self._principal.user_id)
        views = await self._documents.primary_documents()
        facts = await self._facts.all_facts()
        stats = await self._applications.stats()
        recent = (
            (await self._applications.list_applications(PageParams(limit=recent_applications)))[0]
            if recent_applications
            else []
        )
        interview_profile = await self._profile.snapshot()

        facts_by_category: dict[str, dict[str, ContextFactOut]] = {}
        for fact in facts:
            redacted = fact.sensitive and not self._facts.reveals_sensitive
            facts_by_category.setdefault(fact.category, {})[fact.key] = ContextFactOut(
                value=None if redacted else fact.value,
                redacted=redacted,
                description=fact.description,
            )

        self._audit.record(
            "context.read",
            "context",
            documents=len(views),
            document_text_included=include_document_text,
            facts=len(facts),
        )
        return ContextOut(
            user=UserOut.model_validate(user),
            scopes=sorted(self._principal.scopes),
            primary_documents=[
                _document_out(view, include_document_text, max_document_chars) for view in views
            ],
            facts=facts_by_category,
            applications=ContextApplicationsOut(
                stats=ApplicationStatsOut(
                    total=stats.total, open=stats.open, by_status=stats.by_status
                ),
                recent=[ApplicationOut.model_validate(application) for application in recent],
            ),
            interview_profile=interview_profile,
            generated_at=utcnow(),
        )


def _document_out(view: DocumentView, include_text: bool, max_chars: int) -> ContextDocumentOut:
    version = view.latest_version
    full_text = version.extracted_text or ""
    text = full_text[:max_chars] if include_text and full_text else None
    return ContextDocumentOut(
        document_id=view.document.id,
        kind=DocumentKind(view.document.kind),
        title=view.document.title,
        description=view.document.description,
        tags=view.document.tags,
        version_number=version.version_number,
        filename=version.filename,
        extraction_status=ExtractionStatus(version.extraction_status),
        text=text,
        char_count=len(full_text),
        truncated=text is not None and len(text) < len(full_text),
    )
