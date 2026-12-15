"""Pages of the dashboard. Each one calls the same services as the REST API."""

import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, FastAPI, Query, Request
from fastapi.staticfiles import StaticFiles
from starlette.responses import RedirectResponse, StreamingResponse

from jobkb.adapters.blob import BlobStore
from jobkb.api.deps import SessionDep, SettingsDep
from jobkb.config import Settings
from jobkb.core.errors import NotFoundError, UnauthorizedError
from jobkb.core.pagination import PageParams
from jobkb.core.security import Scope
from jobkb.modules.applications.router import to_detail_out
from jobkb.modules.applications.schemas import ApplicationOut
from jobkb.modules.applications.service import ApplicationService
from jobkb.modules.context.service import ContextService
from jobkb.modules.documents.router import _content_disposition
from jobkb.modules.documents.schemas import DocumentOut
from jobkb.modules.documents.service import DocumentService
from jobkb.modules.facts.schemas import FactOut
from jobkb.modules.facts.service import FactService
from jobkb.modules.identity.service import IdentityService
from jobkb.modules.profile.service import ProfileService
from jobkb.web.auth import (
    COOKIE_PATH,
    LoginRequired,
    Viewer,
    clear_session_cookie,
    set_session_cookie,
    viewer_from_cookie,
)
from jobkb.web.render import STATIC_DIR, render

router = APIRouter(prefix="/app", include_in_schema=False)

_MAX_KEY_LENGTH = 500


def install_web(app: FastAPI) -> None:
    app.include_router(router)
    app.mount("/app/static", StaticFiles(directory=str(STATIC_DIR)), name="web-static")
    app.add_exception_handler(LoginRequired, _redirect_to_login)


async def _redirect_to_login(request: Request, exc: Exception) -> RedirectResponse:
    response = RedirectResponse(f"{COOKIE_PATH}/login", status_code=303)
    if isinstance(exc, LoginRequired) and exc.clear_cookie:
        clear_session_cookie(response, request.app.state.settings)
    return response


async def get_viewer(request: Request, session: SessionDep) -> Viewer:
    return await viewer_from_cookie(request, session)


ViewerDep = Annotated[Viewer, Depends(get_viewer)]


def _documents(
    request: Request, session: SessionDep, settings: Settings, viewer: Viewer
) -> DocumentService:
    blob_store: BlobStore = request.app.state.blob_store
    return DocumentService(
        session,
        viewer.principal,
        blob_store,
        max_upload_bytes=settings.max_upload_bytes,
        presigned_url_ttl_seconds=settings.presigned_url_ttl_seconds,
    )


def _page_url(path: str, cursor: str | None) -> str | None:
    if cursor is None:
        return None
    return f"{path}?cursor={quote(cursor, safe='')}"


@router.get("/login", name="web-login")
async def login_form(request: Request) -> object:
    return render(request, "login.html", {"viewer": None, "error": None})


@router.post("/login")
async def login_submit(request: Request, session: SessionDep, settings: SettingsDep) -> object:
    form = await request.form()
    value = form.get("api_key")
    raw_key = value.strip() if isinstance(value, str) else ""

    error = "Enter your API key."
    status_code = 422
    if raw_key:
        if len(raw_key) > _MAX_KEY_LENGTH:
            error = "That API key was not accepted."
            status_code = 401
        else:
            try:
                principal = await IdentityService(session).authenticate(raw_key)
            except UnauthorizedError as exc:
                error = (
                    "That API key was not accepted."
                    if exc.code == "invalid_api_key"
                    else (exc.detail or "That API key was not accepted.")
                )
                status_code = 401
            else:
                if not principal.has(Scope.READ):
                    error = "This key needs the read scope to view the knowledge base."
                    status_code = 403
                else:
                    response = RedirectResponse(COOKIE_PATH, status_code=303)
                    set_session_cookie(response, raw_key, settings)
                    return response

    return render(
        request,
        "login.html",
        {"viewer": None, "error": error},
        status_code=status_code,
    )


@router.post("/logout")
async def logout(settings: SettingsDep) -> RedirectResponse:
    response = RedirectResponse(f"{COOKIE_PATH}/login", status_code=303)
    clear_session_cookie(response, settings)
    return response


@router.get("", name="web-home")
async def home(
    request: Request, session: SessionDep, settings: SettingsDep, viewer: ViewerDep
) -> object:
    documents = _documents(request, session, settings, viewer)
    facts = FactService(session, viewer.principal)
    applications = ApplicationService(session, viewer.principal)
    context = await ContextService(
        session, viewer.principal, documents=documents, facts=facts, applications=applications
    ).build(include_document_text=False, max_document_chars=1, recent_applications=5)
    fact_count = sum(len(category) for category in context.facts.values())
    return render(
        request,
        "home.html",
        {
            "viewer": viewer,
            "context": context,
            "fact_count": fact_count,
            "upcoming": await applications.upcoming(),
        },
    )


@router.get("/documents", name="web-documents")
async def documents_page(
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    viewer: ViewerDep,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> object:
    service = _documents(request, session, settings, viewer)
    views, next_cursor = await service.list_documents(PageParams(cursor=cursor))
    return render(
        request,
        "documents.html",
        {
            "viewer": viewer,
            "documents": [
                DocumentOut.from_parts(view.document, view.latest_version) for view in views
            ],
            "next_url": _page_url("/app/documents", next_cursor),
        },
    )


@router.get("/documents/{document_id}", name="web-document")
async def document_page(
    document_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    viewer: ViewerDep,
) -> object:
    service = _documents(request, session, settings, viewer)
    try:
        text = await service.get_text(document_id)
        versions = await service.list_versions(document_id)
    except NotFoundError:
        return render(
            request,
            "not_found.html",
            {"viewer": viewer, "what": "That document"},
            status_code=404,
        )
    return render(
        request,
        "document.html",
        {
            "viewer": viewer,
            "document": DocumentOut.from_parts(text.document, text.latest_version),
            "text": text.latest_version.extracted_text,
            "versions": versions,
        },
    )


@router.get("/documents/{document_id}/file", name="web-document-file")
async def document_file(
    document_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    settings: SettingsDep,
    viewer: ViewerDep,
    version: Annotated[int | None, Query(ge=1)] = None,
) -> StreamingResponse:
    service = _documents(request, session, settings, viewer)
    document_version, stream = await service.open_download(document_id, version)
    return StreamingResponse(
        stream,
        media_type=document_version.content_type,
        headers={
            "Content-Length": str(document_version.size_bytes),
            "Content-Disposition": _content_disposition(document_version.filename),
            "ETag": f'"{document_version.sha256}"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.get("/facts", name="web-facts")
async def facts_page(request: Request, session: SessionDep, viewer: ViewerDep) -> object:
    service = FactService(session, viewer.principal)
    facts = await service.all_facts()
    grouped: dict[str, list[FactOut]] = {}
    for fact in facts:
        grouped.setdefault(fact.category, []).append(
            FactOut.from_fact(fact, reveal_sensitive=service.reveals_sensitive)
        )
    return render(
        request,
        "facts.html",
        {"viewer": viewer, "groups": list(grouped.items())},
    )


@router.get("/applications", name="web-applications")
async def applications_page(
    request: Request,
    session: SessionDep,
    viewer: ViewerDep,
    cursor: Annotated[str | None, Query(max_length=1024)] = None,
) -> object:
    service = ApplicationService(session, viewer.principal)
    applications, next_cursor = await service.list_applications(PageParams(cursor=cursor))
    return render(
        request,
        "applications.html",
        {
            "viewer": viewer,
            "applications": [ApplicationOut.model_validate(item) for item in applications],
            "next_url": _page_url("/app/applications", next_cursor),
        },
    )


@router.get("/applications/{application_id}", name="web-application")
async def application_page(
    application_id: uuid.UUID,
    request: Request,
    session: SessionDep,
    viewer: ViewerDep,
) -> object:
    service = ApplicationService(session, viewer.principal)
    try:
        detail = await service.get(application_id)
    except NotFoundError:
        return render(
            request,
            "not_found.html",
            {"viewer": viewer, "what": "That application"},
            status_code=404,
        )
    return render(
        request,
        "application.html",
        {"viewer": viewer, "application": to_detail_out(detail)},
    )


@router.get("/profile", name="web-profile")
async def profile_page(request: Request, session: SessionDep, viewer: ViewerDep) -> object:
    profile = await ProfileService(session, viewer.principal).get()
    return render(request, "profile.html", {"viewer": viewer, "profile": profile})
