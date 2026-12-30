"""FastAPI server for GroundVoice — HTTP API and static single-page application."""

from __future__ import annotations

import base64
import inspect
import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import quote

import uvicorn
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from app import auth, coach, crm, csvio, gcal, live_stt, llm, planner, predict, prep, profile, stt, tts
from app.config import BASE_DIR, detect_engines, get_db_path, get_port, is_google_calendar_configured
from app.db import get_conn, init_db, row_to_dict
from app.models import (
    AcceptInviteRequest,
    ApplyTemplateRequest,
    CoachReplyRequest,
    CoachScheduleRequest,
    CoachStartRequest,
    ConfirmPlanRequest,
    CreateInviteRequest,
    CreateMeetingRequest,
    CreateProspectRequest,
    LoginRequest,
    NoteRequest,
    PrepBrief,
    ProductProfileUpdate,
    SignupRequest,
    TTSRequest,
    UpdateActivityRequest,
    UpdateMemberRequest,
)

logger = logging.getLogger("groundvoice.api")
STATIC_DIR = BASE_DIR / "static"


def _sync_uvicorn_port_from_env() -> None:
    """Allow `PORT=4600 uvicorn app.main:app` (without --port) to honour PORT (default 3012)."""
    if any(arg == "--port" or arg.startswith("--port=") for arg in sys.argv):
        return
    if "UVICORN_PORT" in os.environ:
        return
    target_port = get_port()
    frame = inspect.currentframe()
    try:
        while frame is not None:
            self_obj = frame.f_locals.get("self")
            if isinstance(self_obj, uvicorn.Config):
                self_obj.port = target_port
            elif isinstance(self_obj, uvicorn.Server) and hasattr(self_obj, "config"):
                self_obj.config.port = target_port
            frame = frame.f_back
    finally:
        del frame


_sync_uvicorn_port_from_env()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _sync_uvicorn_port_from_env()
    db_path = get_db_path()
    init_db(db_path)
    # Auto-seed database when starting completely empty (default DB or AUTO_SEED=force on Cloud Run /tmp)
    auto_seed = os.environ.get("AUTO_SEED", "1")
    if (auto_seed == "force") or (auto_seed != "0" and db_path == (BASE_DIR / "data" / "app.db")):
        with get_conn(db_path) as conn:
            cnt = int(conn.execute("SELECT COUNT(*) AS c FROM customers").fetchone()["c"])
        if cnt == 0:
            from scripts.seed import seed_db

            seed_db(db_path=db_path)
    yield


app = FastAPI(
    title="GroundVoice",
    description="Voice-first CRM copilot for ground sales staff",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(auth.AuthMiddleware)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_spa() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/login", include_in_schema=False)
@app.get("/signup", include_in_schema=False)
@app.get("/invite/{token}", include_in_schema=False)
def serve_login(token: str | None = None) -> FileResponse:
    _ = token
    return FileResponse(str(STATIC_DIR / "login.html"))


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "engines": detect_engines(),
        "model_loaded": predict.is_model_loaded(),
    }


@app.post("/api/auth/signup")
def auth_signup(request: Request, payload: dict[str, Any] = Body(...)) -> JSONResponse:
    try:
        parsed = SignupRequest.model_validate(payload)
        ip = request.client.host if request.client else None
        ua = request.headers.get("user-agent")
        token, result = auth.signup_owner(
            email=parsed.email,
            password=parsed.password,
            name=parsed.name,
            workspace_name=parsed.workspace_name,
            ip=ip,
            user_agent=ua,
        )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    resp = JSONResponse(status_code=201, content=result)
    auth.set_session_cookie(resp, token)
    return resp


@app.post("/api/auth/login")
def auth_login(request: Request, payload: dict[str, Any] = Body(...)) -> JSONResponse:
    try:
        parsed = LoginRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        ip = request.client.host if request.client else None
        ua = request.headers.get("user-agent")
        token, result = auth.login_user(
            email=parsed.email,
            password=parsed.password,
            ip=ip,
            user_agent=ua,
        )
    except auth.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    resp = JSONResponse(status_code=200, content=result)
    auth.set_session_cookie(resp, token)
    return resp


@app.post("/api/auth/logout")
def auth_logout(request: Request) -> JSONResponse:
    token = request.cookies.get(auth.COOKIE_NAME)
    if token:
        auth.revoke_session(token)
    resp = JSONResponse(status_code=200, content={"ok": True})
    auth.clear_session_cookie(resp)
    return resp


@app.get("/api/me")
def get_me(request: Request) -> dict[str, Any]:
    user = auth.current_user_from_request(request)
    ws_id = request.state.workspace["id"]
    prof = profile.get_profile(ws_id)
    return {
        "user": user,
        "workspace": request.state.workspace,
        "role": request.state.role,
        "profile": {
            "product_name": prof["product_name"],
            "crm_label": prof["crm_label"],
        },
    }


@app.get("/api/workspace/members")
def workspace_members(request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    return {"members": auth.list_workspace_members(ws_id)}


@app.patch("/api/workspace/members/{user_id}")
def workspace_update_member(
    user_id: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    auth.require_role(request.state.role, "owner")
    try:
        parsed = UpdateMemberRequest.model_validate(payload)
        updated = auth.update_member(
            workspace_id=request.state.workspace["id"],
            target_user_id=user_id,
            role=parsed.role,
            status=parsed.status,
        )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return {"member": updated}


@app.post("/api/workspace/invites")
def workspace_create_invite(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> JSONResponse:
    auth.require_role(request.state.role, "owner", "manager")
    user = auth.current_user_from_request(request)
    try:
        parsed = CreateInviteRequest.model_validate(payload)
        created = auth.create_invite(
            workspace_id=request.state.workspace["id"],
            invited_by=user["id"],
            actor_role=request.state.role,
            email=parsed.email,
            role=parsed.role,
        )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return JSONResponse(status_code=201, content=created)


@app.get("/api/workspace/invites")
def workspace_list_invites(request: Request) -> dict[str, Any]:
    auth.require_role(request.state.role, "owner", "manager")
    return {"invites": auth.list_pending_invites(request.state.workspace["id"])}


@app.delete("/api/workspace/invites/{invite_id}")
def workspace_delete_invite(invite_id: str, request: Request) -> dict[str, Any]:
    auth.require_role(request.state.role, "owner", "manager")
    try:
        return auth.revoke_invite(request.state.workspace["id"], invite_id)
    except auth.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@app.post("/api/invites/{token}/accept")
def invite_accept(
    token: str,
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> JSONResponse:
    try:
        parsed = AcceptInviteRequest.model_validate(payload)
        ip = request.client.host if request.client else None
        ua = request.headers.get("user-agent")
        session_token, result = auth.accept_invite(
            token=token,
            name=parsed.name,
            password=parsed.password,
            ip=ip,
            user_agent=ua,
        )
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    resp = JSONResponse(status_code=200, content=result)
    auth.set_session_cookie(resp, session_token)
    return resp


@app.get("/api/profile")
def get_product_profile(request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    meta = profile.get_profile_meta(ws_id)
    return {
        "profile": meta["profile"],
        "template_slug": meta["template_slug"],
    }


@app.put("/api/profile")
def update_product_profile(
    request: Request,
    payload: dict[str, Any] = Body(...),
) -> dict[str, Any]:
    auth.require_role(request.state.role, "owner", "manager")
    ws_id = request.state.workspace["id"]
    try:
        parsed = ProductProfileUpdate.model_validate(payload)
        updates = parsed.model_dump(exclude_unset=True)
        saved = profile.save_profile(updates, ws_id)
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    meta = profile.get_profile_meta(ws_id)
    return {
        "profile": saved,
        "template_slug": meta["template_slug"],
    }


@app.get("/api/profile/templates")
def get_profile_templates() -> dict[str, Any]:
    return {"templates": profile.list_templates()}


@app.post("/api/profile/apply-template")
def apply_profile_template(
    request: Request,
    payload: dict[str, Any] = Body(default={}),
) -> dict[str, Any]:
    auth.require_role(request.state.role, "owner", "manager")
    ws_id = request.state.workspace["id"]
    try:
        parsed = ApplyTemplateRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    slug = parsed.slug.strip()
    if not slug:
        raise HTTPException(status_code=400, detail="Template slug is required.")
    try:
        saved = profile.apply_template(slug, ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "profile": saved,
        "template_slug": slug,
    }


@app.get("/api/customers")
def customers_search(request: Request, q: str = Query(default="")) -> list[dict[str, Any]]:
    ws_id = request.state.workspace["id"]
    return crm.search_customers(query=q, limit=10, workspace_id=ws_id)


@app.post("/api/voice")
async def voice_to_plan(
    request: Request,
    audio: UploadFile = File(...),
    rep: str | None = Form(default=None),
) -> Any:
    ws_id = request.state.workspace["id"]
    effective_rep = (rep or "").strip() or request.state.user["name"]
    audio_bytes = await audio.read()
    try:
        transcript = stt.transcribe(audio_bytes, mime=audio.content_type or "audio/webm")
    except stt.STTUnavailableError as exc:
        return JSONResponse(status_code=501, content={"ok": False, "detail": str(exc)})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    transcript = llm.clean_transcript(transcript)
    try:
        plan = planner.build_plan(transcript=transcript, rep=effective_rep, workspace_id=ws_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"transcript": transcript, "plan": plan}


@app.websocket("/ws/stt")
async def websocket_stt(
    websocket: WebSocket,
    lang: str | None = Query(default=None),
) -> None:
    session_ctx = auth.authenticate_websocket(websocket)
    if session_ctx is None:
        await websocket.accept()
        await websocket.close(code=4401, reason="Not authenticated")
        return
    await live_stt.relay_websocket(websocket, language_code=lang)


@app.post("/api/tts")
def text_to_speech(req: TTSRequest) -> Any:
    try:
        audio_bytes = tts.synthesize(req.text, language=req.language)
    except tts.TTSUnavailableError as exc:
        return JSONResponse(status_code=501, content={"ok": False, "detail": str(exc)})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
        "mime": "audio/mpeg",
    }


@app.get("/api/tts/stream")
def text_to_speech_stream(
    text: str = Query(...),
    lang: str | None = Query(default=None),
) -> Any:
    if not text or not text.strip():
        raise HTTPException(status_code=400, detail="Text for speech synthesis cannot be empty.")

    try:
        chunks = tts.stream_synthesize(text, lang)
    except tts.TTSUnavailableError as exc:
        return JSONResponse(status_code=501, content={"ok": False, "detail": str(exc)})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return StreamingResponse(
        chunks,
        media_type="audio/mpeg",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/note")
def note_to_plan(request: Request, req: NoteRequest) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    effective_rep = (req.rep or "").strip() or request.state.user["name"]
    try:
        plan = planner.build_plan(transcript=req.transcript, rep=effective_rep, workspace_id=ws_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"transcript": plan["transcript"], "plan": plan}


@app.post("/api/plans/{plan_id}/confirm")
def confirm_plan(
    plan_id: str,
    request: Request,
    req: ConfirmPlanRequest | None = Body(default=None),
) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    body = req or ConfirmPlanRequest()
    overrides: dict[str, Any] = {}
    if body.deal is not None:
        overrides["deal"] = body.deal.model_dump()
    if body.note is not None:
        overrides["note"] = body.note
    if body.tasks is not None:
        overrides["tasks"] = [t.model_dump() for t in body.tasks]
    if body.meeting is not None:
        overrides["meeting"] = body.meeting.model_dump()

    try:
        receipt = crm.apply_plan(
            plan_id=plan_id,
            customer_id=body.customer_id,
            overrides=overrides or None,
            workspace_id=ws_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    user = getattr(request.state, "user", None)
    if user and not receipt.get("already") and receipt.get("event_id"):
        try:
            with get_conn() as conn:
                ev_row = row_to_dict(
                    conn.execute(
                        "SELECT * FROM events WHERE id = ?",
                        (int(receipt["event_id"]),),
                    ).fetchone()
                )
            if ev_row:
                pushed = gcal.push_meeting(user["id"], ev_row)
                if pushed and pushed.get("html_link"):
                    receipt["google_html_link"] = pushed["html_link"]
        except Exception as exc:
            logger.warning("Google Calendar auto-sync failed for plan %s: %s", plan_id, exc)
    return receipt


@app.post("/api/plans/{plan_id}/cancel")
def cancel_plan(plan_id: str, request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return crm.cancel_plan(plan_id, workspace_id=ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/plans/{plan_id}/prep")
def plan_prep(plan_id: str, request: Request) -> dict[str, Any]:
    """Generate call prep directly from a pending plan (delegates to deal prep when linked)."""
    ws_id = request.state.workspace["id"]
    with get_conn() as conn:
        row = row_to_dict(
            conn.execute(
                "SELECT payload FROM plans WHERE id = ? AND workspace_id = ?",
                (plan_id, ws_id),
            ).fetchone()
        )
    if not row:
        raise HTTPException(status_code=404, detail=f"Plan {plan_id} not found")
    payload = json.loads(row["payload"])
    if payload.get("deal_id"):
        try:
            return prep.call_prep(int(payload["deal_id"]), workspace_id=ws_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    cust = (payload.get("customer") or {}).get("match") or (payload.get("customer") or {}).get("extracted") or {}
    deal = payload.get("deal") or {}
    prof = profile.get_profile(ws_id)
    product_name = prof["product_name"]
    category = prof["category"]
    pricing_model = prof.get("pricing_model") or "Standard B2B plan"
    value_props = "; ".join(prof.get("value_props") or []) or "N/A"
    known_comps = ", ".join(prof.get("competitors") or []) or "None listed"
    prompt = f"""Prepare a concise B2B call prep brief for selling {product_name} ({category}) to a new prospect.

PRODUCT: {product_name}
CATEGORY: {category}
PRICING_MODEL: {pricing_model}
VALUE_PROPS: {value_props}
KNOWN_COMPETITORS: {known_comps}
CUSTOMER: {cust.get('name') or 'Prospect'}
COMPANY: {cust.get('company') or 'Prospect Account'}
INDUSTRY: B2B operations
STAGE: {deal.get('stage') or 'qualified'}
AMOUNT: {deal.get('amount') or 15000}
COMPETITOR: {deal.get('competitor') or 'none'}
RECENT_NOTES: {payload.get('note') or payload.get('transcript') or ''}
"""
    with profile.workspace_scope(ws_id):
        raw = llm.call_structured(prompt, PrepBrief)
    parsed = PrepBrief.model_validate(raw).model_dump()
    parsed["engine"] = llm.get_last_engine()
    return parsed


@app.get("/api/deals")
def get_deals(request: Request, stage: str | None = Query(default=None)) -> list[dict[str, Any]]:
    ws_id = request.state.workspace["id"]
    return crm.list_deals(stage=stage, workspace_id=ws_id)


@app.get("/api/deals/{deal_id}")
def get_deal(deal_id: int, request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        detail = crm.get_deal_detail(deal_id, workspace_id=ws_id)
        return {**detail["deal"], **detail}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/deals/{deal_id}/predict")
def predict_deal(deal_id: int, request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return predict.score(deal_id, persist=True, workspace_id=ws_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/deals/{deal_id}/prep")
def prep_deal(
    deal_id: int,
    request: Request,
    refresh: bool = Query(default=False),
) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return prep.call_prep(deal_id, force_refresh=refresh, workspace_id=ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/stats")
def stats(request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    return crm.get_stats(workspace_id=ws_id)


@app.get("/api/dashboard")
def dashboard(
    request: Request,
    rep: str | None = Query(default=None),
) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    effective_rep = (rep or "").strip() or request.state.user["name"]
    return crm.get_dashboard(rep=effective_rep, workspace_id=ws_id)


@app.get("/api/crm/overview")
def crm_overview(request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    return crm.get_crm_overview(workspace_id=ws_id)


@app.post("/api/import/csv")
async def import_csv_route(
    request: Request,
    file: UploadFile = File(...),
    dry_run: bool = Query(default=False),
) -> dict[str, Any]:
    auth.require_role(request.state.role, "owner", "manager")
    ws_id = request.state.workspace["id"]
    rep = request.state.user["name"]
    data = await file.read(csvio.MAX_CSV_BYTES + 1)
    if len(data) > csvio.MAX_CSV_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"CSV file exceeds the {csvio.MAX_CSV_BYTES // (1024 * 1024)} MB size limit.",
        )
    try:
        return csvio.import_csv(
            data=data,
            workspace_id=ws_id,
            rep=rep,
            dry_run=dry_run,
        )
    except csvio.CSVImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc


@app.get("/api/export/csv")
def export_csv_route(
    request: Request,
    entity: str = Query(default="customers"),
) -> Response:
    auth.current_user_from_request(request)
    ws_id = request.state.workspace["id"]
    try:
        filename, csv_text = csvio.build_export_csv(entity=entity, workspace_id=ws_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@app.post("/api/prospects")
def create_prospect(request: Request, req: CreateProspectRequest) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    effective_rep = (req.rep or "").strip() or request.state.user["name"]
    try:
        return crm.create_prospect(
            name=req.name,
            company=req.company,
            email=req.email,
            phone=req.phone,
            city=req.city,
            industry=req.industry,
            title=req.title,
            deal_title=req.deal_title,
            stage=req.stage,
            amount=req.amount,
            notes=req.notes,
            rep=effective_rep,
            workspace_id=ws_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/integrations/google/status")
def google_calendar_status(request: Request) -> dict[str, Any]:
    user = auth.current_user_from_request(request)
    return gcal.get_status(user["id"])


@app.get("/api/integrations/google/connect")
def google_calendar_connect(request: Request) -> dict[str, Any]:
    user = auth.current_user_from_request(request)
    ws_id = request.state.workspace["id"]
    if not is_google_calendar_configured():
        raise HTTPException(
            status_code=503,
            detail="Google Calendar is not configured on this server",
        )
    try:
        auth_url = gcal.build_auth_url(user["id"], ws_id)
    except gcal.GCalError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return {"auth_url": auth_url}


@app.get("/api/integrations/google/callback")
def google_calendar_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
) -> RedirectResponse:
    if error:
        return RedirectResponse(
            url=f"/?calendar=error&reason={quote(error, safe='')}",
            status_code=302,
        )
    if not code or not state:
        return RedirectResponse(
            url="/?calendar=error&reason=missing_params",
            status_code=302,
        )
    try:
        gcal.handle_callback(code=code, state=state)
    except gcal.GCalError as exc:
        reason = quote(exc.detail or "oauth_error", safe="")
        return RedirectResponse(
            url=f"/?calendar=error&reason={reason}",
            status_code=302,
        )
    except Exception:
        return RedirectResponse(
            url="/?calendar=error&reason=unexpected_error",
            status_code=302,
        )
    return RedirectResponse(url="/?calendar=connected", status_code=302)


@app.post("/api/integrations/google/disconnect")
def google_calendar_disconnect(request: Request) -> dict[str, Any]:
    user = auth.current_user_from_request(request)
    gcal.disconnect(user["id"])
    return {"ok": True}


@app.post("/api/integrations/google/sync")
def google_calendar_sync(request: Request) -> dict[str, int]:
    user = auth.current_user_from_request(request)
    return gcal.sync_upcoming_events(user["id"], limit=25)


@app.get("/api/events/{event_id}/ics")
def event_download_ics(event_id: int, request: Request) -> Response:
    auth.current_user_from_request(request)
    with get_conn() as conn:
        ev = row_to_dict(
            conn.execute(
                """
                SELECT e.*, d.title AS deal_title, d.last_note AS deal_last_note,
                       c.name AS customer_name, c.company AS company, c.city AS city
                FROM events e
                LEFT JOIN deals d ON d.id = e.deal_id
                LEFT JOIN customers c ON c.id = d.customer_id
                WHERE e.id = ?
                """,
                (event_id,),
            ).fetchone()
        )
    if not ev:
        raise HTTPException(status_code=404, detail=f"Event {event_id} not found")

    desc_parts: list[str] = []
    if ev.get("customer_name") or ev.get("company"):
        who = " — ".join(p for p in (ev.get("customer_name"), ev.get("company")) if p)
        desc_parts.append(f"Account: {who}")
    if ev.get("attendees"):
        desc_parts.append(f"Attendees: {ev['attendees']}")
    if ev.get("deal_last_note"):
        desc_parts.append(str(ev["deal_last_note"]))

    ics_content = gcal.build_ics(
        summary=str(ev.get("title") or "Meeting"),
        description="\n".join(desc_parts),
        start_at=str(ev.get("start_at") or ""),
        end_at=ev.get("end_at"),
        location=ev.get("city"),
        uid=f"groundvoice-event-{event_id}@groundvoice.local",
    )
    return Response(
        content=ics_content,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="meeting-{event_id}.ics"',
        },
    )


@app.post("/api/meetings")
def create_meeting(request: Request, req: CreateMeetingRequest) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    effective_rep = (req.rep or "").strip() or request.state.user["name"]
    try:
        result = crm.create_meeting(
            title=req.title,
            start=req.start,
            customer_id=req.customer_id,
            deal_id=req.deal_id,
            customer_name=req.customer_name,
            company=req.company,
            attendees=req.attendees,
            notes=req.notes,
            rep=effective_rep,
            workspace_id=ws_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    user = getattr(request.state, "user", None)
    if user and result.get("event"):
        try:
            pushed = gcal.push_meeting(
                user["id"],
                result["event"],
                description=(req.notes or "").strip(),
            )
            with get_conn() as conn:
                fresh_ev = row_to_dict(
                    conn.execute(
                        "SELECT * FROM events WHERE id = ?",
                        (int(result["event"]["id"]),),
                    ).fetchone()
                )
            if fresh_ev:
                result["event"] = fresh_ev
            if pushed and pushed.get("html_link"):
                result["google_html_link"] = pushed["html_link"]
        except Exception as exc:
            logger.warning("Google Calendar auto-sync failed for meeting: %s", exc)
    return result


@app.patch("/api/activities/{activity_id}")
def update_activity(
    activity_id: int,
    request: Request,
    req: UpdateActivityRequest,
) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return crm.update_activity_status(
            activity_id=activity_id, status=req.status, workspace_id=ws_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/coach")
def coach_list_sessions(request: Request) -> list[dict[str, Any]]:
    ws_id = request.state.workspace["id"]
    return coach.list_sessions(workspace_id=ws_id)


@app.post("/api/coach/start")
def coach_start(
    request: Request,
    req: CoachStartRequest | None = Body(default=None),
) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    body = req or CoachStartRequest()
    effective_rep = (body.rep or "").strip() or request.state.user["name"]
    try:
        return coach.start_session(
            customer_id=body.customer_id, rep=effective_rep, workspace_id=ws_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/coach/{session_id}")
def coach_get_session(session_id: str, request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return coach.get_session(session_id, workspace_id=ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/coach/{session_id}/reply")
def coach_reply(
    session_id: str,
    request: Request,
    req: CoachReplyRequest,
) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return coach.reply(session_id=session_id, message=req.message, workspace_id=ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/coach/{session_id}/reply/stream")
def coach_reply_stream(
    session_id: str,
    request: Request,
    req: CoachReplyRequest,
) -> Any:
    """NDJSON stream of a coach turn: sentence events (for early TTS) then the final session payload."""
    ws_id = request.state.workspace["id"]
    # Validate first so a missing session is a clean 404 (not a broken stream).
    try:
        coach.get_session(session_id, workspace_id=ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _gen() -> Any:
        try:
            it = iter(
                coach.reply_stream(
                    session_id=session_id, message=req.message, workspace_id=ws_id
                )
            )
            while True:
                with profile.workspace_scope(ws_id):
                    try:
                        ev = next(it)
                    except StopIteration:
                        break
                yield json.dumps(ev, ensure_ascii=False) + "\n"
        except Exception as exc:  # never leave the client without a terminal event
            logger.warning("reply_stream failed for %s: %s", session_id, exc)
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"

    return StreamingResponse(
        _gen(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@app.post("/api/coach/{session_id}/voice")
async def coach_voice_turn(
    session_id: str,
    request: Request,
    audio: UploadFile = File(...),
    rep: str | None = Form(default=None),
    speak: bool = Query(default=True),
) -> Any:
    _ = rep
    ws_id = request.state.workspace["id"]
    audio_bytes = await audio.read()
    try:
        raw_transcript = stt.transcribe(audio_bytes, mime=audio.content_type or "audio/webm")
    except stt.STTUnavailableError as exc:
        return JSONResponse(status_code=501, content={"ok": False, "detail": str(exc)})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not raw_transcript.strip():
        raise HTTPException(status_code=400, detail="Audio transcription returned empty text.")

    transcript = llm.clean_transcript(raw_transcript)
    prev_msg_count = 0
    try:
        prev_sess = coach.get_session(session_id, workspace_id=ws_id)
        prev_msg_count = len(prev_sess.get("messages") or [])
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    try:
        session = coach.reply(
            session_id=session_id, message=raw_transcript, workspace_id=ws_id
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    session_msgs = session.get("messages") or []
    turn_added = len(session_msgs) > prev_msg_count

    coach_text = ""
    if turn_added:
        for msg in reversed(session_msgs):
            if msg.get("role") == "coach" and msg.get("content"):
                coach_text = str(msg["content"]).strip()
                break

    audio_b64: str | None = None
    if speak and coach_text:
        try:
            mp3_bytes = tts.synthesize(coach_text)
            audio_b64 = base64.b64encode(mp3_bytes).decode("ascii")
        except Exception as exc:
            logger.warning("TTS synthesis failed for session %s: %s", session_id, exc)
            audio_b64 = None

    return {
        "transcript": transcript,
        "session": session,
        "audio_b64": audio_b64,
        "mime": "audio/mpeg",
    }


@app.post("/api/coach/{session_id}/schedule")
def coach_schedule(
    session_id: str,
    request: Request,
    req: CoachScheduleRequest,
) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        result = coach.schedule(
            session_id=session_id,
            start_iso=req.start,
            title=req.title,
            attendees=req.attendees,
            workspace_id=ws_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    user = getattr(request.state, "user", None)
    if user and result.get("event"):
        try:
            pushed = gcal.push_meeting(user["id"], result["event"])
            with get_conn() as conn:
                fresh_ev = row_to_dict(
                    conn.execute(
                        "SELECT * FROM events WHERE id = ?",
                        (int(result["event"]["id"]),),
                    ).fetchone()
                )
            if fresh_ev:
                result["event"].update(fresh_ev)
            if pushed and pushed.get("html_link"):
                result["google_html_link"] = pushed["html_link"]
        except Exception as exc:
            logger.warning("Google Calendar auto-sync failed for coach schedule: %s", exc)
    return result


@app.post("/api/coach/{session_id}/save-note")
def coach_save_note(session_id: str, request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return coach.save_note(session_id=session_id, workspace_id=ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/coach/{session_id}/sync-crm")
def coach_sync_crm(session_id: str, request: Request) -> dict[str, Any]:
    ws_id = request.state.workspace["id"]
    try:
        return coach.sync_to_crm(session_id=session_id, workspace_id=ws_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=get_port(), reload=False)
