"""Version 1 of the HTTP API. Breaking changes go into a new version, not here."""

from fastapi import APIRouter

from jobkb.modules.applications.router import router as applications_router
from jobkb.modules.audit.router import router as audit_router
from jobkb.modules.context.router import router as context_router
from jobkb.modules.documents.router import router as documents_router
from jobkb.modules.facts.router import router as facts_router
from jobkb.modules.identity.router import router as identity_router
from jobkb.modules.profile.router import router as profile_router

router = APIRouter(prefix="/v1")
router.include_router(identity_router)
router.include_router(context_router)
router.include_router(documents_router)
router.include_router(facts_router)
router.include_router(applications_router)
router.include_router(profile_router)
router.include_router(audit_router)
