"""Envoi SMTP des seuls brouillons approuvés par un humain.

Contrôles appliqués juste avant chaque envoi (même si l'interface a été contournée) :
brouillon 'approuve', prospect 'valide', base légale autorisant l'envoi, validation DG
pour les sujets sensibles, adresse hors liste d'opposition, plafond quotidien.
"""
from __future__ import annotations

import logging
import smtplib
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from pathlib import Path

from . import db
from .config import settings

log = logging.getLogger("gcitt.mailer")

FOOTER = {
    "fr": "\n\n--\n{postal}\nVous recevez ce message car vos coordonnées professionnelles sont publiées "
          "({source}). Pour ne plus recevoir nos messages : {unsub}",
    "en": "\n\n--\n{postal}\nYou are receiving this message because your business contact details are "
          "publicly listed ({source}). To stop receiving our messages: {unsub}",
}


def unsubscribe_url(token: str) -> str:
    return f"{settings.public_base_url}/desinscription/{token}"


def build_message(draft: dict, lead: dict) -> EmailMessage:
    unsub = unsubscribe_url(lead["unsubscribe_token"])
    footer = FOOTER.get(draft["language"], FOOTER["en"]).format(
        postal=settings.mail_postal_address, source=lead["source_url"], unsub=unsub
    )
    msg = EmailMessage()
    msg["Subject"] = draft["subject"]
    msg["From"] = formataddr((settings.mail_from_name, settings.mail_from_address))
    msg["To"] = lead["email"]
    if settings.mail_reply_to:
        msg["Reply-To"] = settings.mail_reply_to
    msg["Message-ID"] = make_msgid(domain=settings.mail_from_address.split("@")[-1] or None)
    msg["List-Unsubscribe"] = f"<{unsub}>"
    msg["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
    msg.set_content(draft["body"] + footer)
    return msg


def blocking_reason(conn, draft: dict, lead: dict) -> str | None:
    if draft["status"] != "approuve":
        return "brouillon non approuvé"
    if lead["status"] != "valide":
        return "prospect non validé"
    if lead["legal_basis"] not in db.SENDABLE_LEGAL_BASES:
        return "base légale non déterminée"
    if draft["sensitive"] and not (draft["approved_by"] or "").startswith("DG:"):
        return "sujet sensible : validation de la Direction Générale requise"
    if not lead["email"]:
        return "aucune adresse"
    if db.is_suppressed(conn, lead["email"]):
        return "adresse sur la liste d'opposition"
    return None


def sent_today(conn) -> int:
    today = db.now()[:10]
    return conn.execute("SELECT COUNT(*) FROM drafts WHERE status='envoye' AND substr(sent_at,1,10)=?",
                        (today,)).fetchone()[0]


def send_approved(actor: str, db_path: Path | None = None, draft_ids: list[int] | None = None,
                  pause_seconds: float = 3.0) -> dict:
    """Envoie les brouillons approuvés (tous, ou ceux listés). Retourne un bilan."""
    if not (settings.smtp_host and settings.mail_from_address):
        raise RuntimeError("SMTP non configuré (SMTP_HOST, MAIL_FROM_ADDRESS).")
    summary = {"envoyes": 0, "bloques": [], "echecs": [], "plafond_atteint": False}
    with db.session(db_path) as conn:
        sql = "SELECT * FROM drafts WHERE status = 'approuve'"
        params: list = []
        if draft_ids:
            sql += f" AND id IN ({','.join('?' * len(draft_ids))})"
            params = list(draft_ids)
        drafts = db.rows(conn.execute(sql + " ORDER BY approved_at", params))
        if not drafts:
            return summary
        remaining = settings.mail_daily_limit - sent_today(conn)
        smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30)
        try:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password)
            for draft in drafts:
                if remaining <= 0:
                    summary["plafond_atteint"] = True
                    break
                lead = dict(conn.execute("SELECT * FROM leads WHERE id = ?", (draft["lead_id"],)).fetchone())
                reason = blocking_reason(conn, draft, lead)
                if reason:
                    summary["bloques"].append({"draft": draft["id"], "raison": reason})
                    continue
                try:
                    smtp.send_message(build_message(draft, lead))
                except smtplib.SMTPException as exc:
                    conn.execute("UPDATE drafts SET status='echec', error=? WHERE id=?", (str(exc), draft["id"]))
                    db.audit(conn, actor, "send_failed", f"draft {draft['id']}: {exc}")
                    summary["echecs"].append({"draft": draft["id"], "erreur": str(exc)})
                    continue
                conn.execute("UPDATE drafts SET status='envoye', sent_at=? WHERE id=?", (db.now(), draft["id"]))
                db.audit(conn, actor, "send", f"draft {draft['id']} -> {lead['email']}")
                conn.commit()
                summary["envoyes"] += 1
                remaining -= 1
                time.sleep(pause_seconds)
        finally:
            try:
                smtp.quit()
            except smtplib.SMTPException:
                pass
    log.info("bilan envoi : %s", summary)
    return summary
