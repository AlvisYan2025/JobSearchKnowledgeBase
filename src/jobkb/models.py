"""Imports every ORM model so that ``Base.metadata`` is complete.

Alembic and the test suite import this module; anything that defines a table must
be listed here or migrations will not see it.
"""

from jobkb.core.db import Base
from jobkb.core.idempotency import IdempotencyRecord
from jobkb.modules.applications.models import Application, ApplicationDocument, ApplicationEvent
from jobkb.modules.audit.models import AuditEvent
from jobkb.modules.documents.models import Document, DocumentVersion
from jobkb.modules.facts.models import Fact
from jobkb.modules.identity.models import ApiKey, User

__all__ = [
    "ApiKey",
    "Application",
    "ApplicationDocument",
    "ApplicationEvent",
    "AuditEvent",
    "Base",
    "Document",
    "DocumentVersion",
    "Fact",
    "IdempotencyRecord",
    "User",
]
