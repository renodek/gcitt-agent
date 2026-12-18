"""Tableau de validation de la Direction (FastAPI) + page publique de désinscription."""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import secrets
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from . import agent, db, mailer
from .config import settings

log = logging.getLogger("gcitt.web")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
security = HTTPBasic()

MAUTIC_FIELDS = [
    "source_id", "firstname", "lastname", "company", "position", "country_verified", "city", "email",
    "phone", "source_url", "collected_at", "method", "segment", "score", "score_reason",
    "consent_status", "consent_proof", "legal_basis", "usage_restrictions", "review_status",
    "reviewed_by", "reviewed_at", "mautic_status",
]


def create_app(db_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="GCITT — Agent de prospection", docs_url=None, redoc_url=None)
    state = {"mission": None}  # une seule mission à la fois

    def admin(request: Request, creds: HTTPBasicCredentials = Depends(security)) -> str:
        ok_user = secrets.compare_digest(creds.username.encode(), settings.admin_user.encode())
        ok_pass = bool(settings.admin_password) and secrets.compare_digest(
            creds.password.encode(), settings.admin_password.encode())
        if not (ok_user and ok_pass):
            raise HTTPException(401, "Identifiants invalides", headers={"WWW-Authenticate": "Basic"})
        if request.method == "POST":  # protection CSRF simple : même origine exigée
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin and urlparse(origin).netloc != request.url.netloc:
                raise HTTPException(403, "Origine refusée")
        return creds.username

    r = APIRouter(dependencies=[Depends(admin)])

    def page(request: Request, name: str, **ctx):
        return templates.TemplateResponse(request, name, {"mission": state["mission"], **ctx})

    def back(url: str) -> RedirectResponse:
        return RedirectResponse(url, status_code=303)

    # ------------------------------------------------------------------ tableau de bord
    @r.get("/", response_class=HTMLResponse)
    def home(request: Request):
        with db.session(db_path) as conn:
            counts = {
                "leads": dict(conn.execute("SELECT status, COUNT(*) FROM leads GROUP BY status").fetchall()),
                "drafts": dict(conn.execute("SELECT status, COUNT(*) FROM drafts GROUP BY status").fetchall()),
                "sent_today": mailer.sent_today(conn),
            }
            reports = db.rows(conn.execute("SELECT * FROM reports ORDER BY id DESC LIMIT 5"))
        return page(request, "home.html", counts=counts, reports=reports, daily_limit=settings.mail_daily_limit)

    async def _mission(kind: str, coro):
        state["mission"] = kind
        try:
            await coro
        except Exception:  # noqa: BLE001 - on journalise toute erreur de mission
            log.exception("mission %s en échec", kind)
        finally:
            state["mission"] = None

    @r.post("/missions/research")
    async def run_research(brief: str = Form(...), target: int = Form(15), user: str = Depends(admin)):
        if state["mission"]:
            raise HTTPException(409, "Une mission est déjà en cours.")
        with db.session(db_path) as conn:
            db.audit(conn, user, "launch_research", brief[:300])
        asyncio.create_task(_mission("recherche", agent.research_leads(brief, target, db_path)))
        return back("/")

    @r.post("/missions/drafts")
    async def run_drafts(limit: int = Form(10), instructions: str = Form(""), user: str = Depends(admin)):
        if state["mission"]:
            raise HTTPException(409, "Une mission est déjà en cours.")
        with db.session(db_path) as conn:
            db.audit(conn, user, "launch_drafts", instructions[:300])
        asyncio.create_task(_mission("rédaction", agent.draft_emails(limit, instructions, db_path)))
        return back("/")

    # ------------------------------------------------------------------ prospects
    @r.get("/leads", response_class=HTMLResponse)
    def leads(request: Request, status: str = "a_examiner"):
        with db.session(db_path) as conn:
            data = db.rows(conn.execute("SELECT * FROM leads WHERE status = ? ORDER BY score DESC, id DESC",
                                        (status,)))
        return page(request, "leads.html", leads=data, status=status, statuses=db.LEAD_STATUSES,
                    legal_bases=db.LEGAL_BASES)

    @r.post("/leads/{lead_id}/review")
    def review_lead(lead_id: int, decision: str = Form(...), legal_basis: str = Form("a_determiner"),
                    email: str = Form(""), consent_proof: str = Form(""), user: str = Depends(admin)):
        if decision not in ("valide", "rejete", "a_examiner") or legal_basis not in db.LEGAL_BASES:
            raise HTTPException(400, "Valeur invalide")
        if decision == "valide" and legal_basis == "a_determiner":
            raise HTTPException(400, "Choisissez une base légale avant de valider ce prospect.")
        if legal_basis == "consentement" and not consent_proof.strip():
            raise HTTPException(400, "La base 'consentement' exige une preuve (date, canal, portée).")
        with db.session(db_path) as conn:
            conn.execute(
                """UPDATE leads SET status=?, legal_basis=?, email=COALESCE(NULLIF(lower(trim(?)),''), email),
                   consent_proof=NULLIF(?,''), consent_status=CASE WHEN ?='consentement' THEN 'donné' ELSE consent_status END,
                   reviewed_by=?, reviewed_at=? WHERE id=?""",
                (decision, legal_basis, email, consent_proof, legal_basis, user, db.now(), lead_id),
            )
            db.audit(conn, user, f"lead_{decision}", f"lead {lead_id} base {legal_basis}")
        return back("/leads")

    # ------------------------------------------------------------------ brouillons
    @r.get("/drafts", response_class=HTMLResponse)
    def drafts(request: Request, status: str = "brouillon"):
        with db.session(db_path) as conn:
            data = db.rows(conn.execute(
                """SELECT d.*, l.organization, l.first_name, l.last_name, l.email, l.source_url, l.legal_basis
                   FROM drafts d JOIN leads l ON l.id = d.lead_id WHERE d.status = ? ORDER BY d.id DESC""",
                (status,)))
        return page(request, "drafts.html", drafts=data, status=status, statuses=db.DRAFT_STATUSES)

    @r.post("/drafts/{draft_id}/review")
    def review_draft(draft_id: int, decision: str = Form(...), subject: str = Form(...), body: str = Form(...),
                     dg: str = Form(""), user: str = Depends(admin)):
        if decision not in ("approuve", "rejete", "brouillon"):
            raise HTTPException(400, "Valeur invalide")
        with db.session(db_path) as conn:
            d = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
            if not d or d["status"] == "envoye":
                raise HTTPException(400, "Brouillon introuvable ou déjà envoyé")
            if decision == "approuve" and d["sensitive"] and not dg:
                raise HTTPException(400, "Sujet sensible : cochez la validation Direction Générale.")
            approver = (f"DG:{user}" if dg else user) if decision == "approuve" else None
            conn.execute(
                "UPDATE drafts SET status=?, subject=?, body=?, approved_by=?, approved_at=? WHERE id=?",
                (decision, subject.strip(), body.strip(), approver,
                 db.now() if decision == "approuve" else None, draft_id),
            )
            db.audit(conn, user, f"draft_{decision}", f"draft {draft_id}")
        return back("/drafts")

    @r.post("/drafts/send")
    def send(user: str = Depends(admin)):
        try:
            summary = mailer.send_approved(user, db_path)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(500, f"Envoi impossible : {exc}") from exc
        with db.session(db_path) as conn:
            db.audit(conn, user, "send_batch", str(summary))
        return back(f"/drafts?status=envoye&bilan={summary['envoyes']}")

    # ------------------------------------------------------------------ rapports, opposition, export
    @r.get("/reports", response_class=HTMLResponse)
    def reports(request: Request):
        with db.session(db_path) as conn:
            data = db.rows(conn.execute("SELECT * FROM reports ORDER BY id DESC LIMIT 50"))
        return page(request, "reports.html", reports=data)

    @r.post("/suppression")
    def add_suppression(email: str = Form(...), reason: str = Form("demande manuelle"), user: str = Depends(admin)):
        with db.session(db_path) as conn:
            db.suppress(conn, email, reason)
            db.audit(conn, user, "suppress", email)
        return back("/")

    @r.get("/export/mautic.csv")
    def export_mautic(user: str = Depends(admin)):
        with db.session(db_path) as conn:
            data = db.rows(conn.execute(
                "SELECT * FROM leads WHERE status='valide' AND legal_basis IN (?,?,?) ORDER BY id",
                db.SENDABLE_LEGAL_BASES))
            data = [x for x in data if not db.is_suppressed(conn, x["email"])]
            db.audit(conn, user, "export_mautic", f"{len(data)} lignes")
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(MAUTIC_FIELDS)
        for x in data:
            w.writerow([x["source_id"], x["first_name"], x["last_name"], x["organization"], x["role"],
                        x["country_verified"], x["city"], x["email"], x["phone"], x["source_url"],
                        x["collected_at"], x["method"], x["segment"], x["score"], x["score_reason"],
                        x["consent_status"], x["consent_proof"], x["legal_basis"], x["usage_restrictions"],
                        x["status"], x["reviewed_by"], x["reviewed_at"], x["mautic_status"]])
        return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=gcitt-mautic.csv"})

    app.include_router(r)

    # ------------------------------------------------------------------ public : désinscription
    @app.get("/desinscription/{token}", response_class=HTMLResponse)
    def unsubscribe_page(request: Request, token: str):
        return templates.TemplateResponse(request, "unsubscribe.html", {"token": token, "done": False})

    @app.post("/desinscription/{token}", response_class=HTMLResponse)
    def unsubscribe(request: Request, token: str):
        with db.session(db_path) as conn:
            lead = conn.execute("SELECT id, email FROM leads WHERE unsubscribe_token = ?", (token,)).fetchone()
            if lead and lead["email"]:
                db.suppress(conn, lead["email"], "désinscription")
                conn.execute("UPDATE drafts SET status='rejete' WHERE lead_id=? AND status IN ('brouillon','approuve')",
                             (lead["id"],))
                db.audit(conn, "public", "unsubscribe", f"lead {lead['id']}")
        # Même réponse que le jeton existe ou non (pas de fuite d'information).
        return templates.TemplateResponse(request, "unsubscribe.html", {"token": token, "done": True})

    @app.get("/healthz")
    def health():
        return {"ok": True}

    return app


app = create_app()
