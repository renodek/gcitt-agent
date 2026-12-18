"""Outils métier exposés à l'agent (serveur MCP en processus).

Volontairement, AUCUN outil n'envoie d'e-mail ni ne valide un prospect :
l'agent ne peut qu'enregistrer des prospects « à examiner » et des brouillons.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from claude_agent_sdk import create_sdk_mcp_server, tool

from . import db

SERVER_NAME = "gcitt"
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Domaines de messagerie grand public : indice d'une adresse personnelle,
# interdite à la collecte web (règle 2 du prompt système).
PERSONAL_DOMAINS = {
    "gmail.com", "yahoo.com", "yahoo.fr", "hotmail.com", "hotmail.fr", "outlook.com",
    "outlook.fr", "live.com", "live.fr", "icloud.com", "me.com", "aol.com", "free.fr",
    "orange.fr", "wanadoo.fr", "sfr.fr", "laposte.net", "gmx.com", "gmx.fr", "proton.me",
    "protonmail.com", "yandex.com", "mail.com",
}


def _text(payload: Any, error: bool = False) -> dict[str, Any]:
    text = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False, indent=1)
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if error:
        result["is_error"] = True
    return result


def _obj(properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


_S = {"type": "string"}


def build_tools(db_path: Path | None = None) -> list:
    """Construit les outils liés à une base donnée (paramétrable pour les tests)."""

    @tool(
        "list_leads",
        "Liste les prospects déjà enregistrés (pour éviter les doublons ou choisir qui contacter). "
        "status : a_examiner | valide | rejete | tous. Les prospects 'valide' sans brouillon sont "
        "ceux pour lesquels rédiger un e-mail.",
        _obj(
            {
                "status": {"type": "string", "enum": ["a_examiner", "valide", "rejete", "tous"]},
                "without_draft_only": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            ["status"],
        ),
    )
    async def list_leads(args: dict[str, Any]) -> dict[str, Any]:
        status = args["status"]
        limit = int(args.get("limit") or 100)
        sql = (
            "SELECT l.id, l.first_name, l.last_name, l.organization, l.role, l.email, l.city, "
            "l.country_verified, l.segment, l.interest, l.score, l.source_url, l.status, "
            "l.agent_notes, (SELECT COUNT(*) FROM drafts d WHERE d.lead_id = l.id "
            "AND d.status <> 'rejete') AS drafts FROM leads l WHERE 1=1"
        )
        params: list[Any] = []
        if status != "tous":
            sql += " AND l.status = ?"
            params.append(status)
        if args.get("without_draft_only"):
            sql += " AND NOT EXISTS (SELECT 1 FROM drafts d WHERE d.lead_id = l.id AND d.status <> 'rejete')"
        sql += " ORDER BY l.id DESC LIMIT ?"
        params.append(limit)
        with db.session(db_path) as conn:
            data = db.rows(conn.execute(sql, params))
        return _text({"count": len(data), "leads": data})

    @tool(
        "save_lead",
        "Enregistre UN prospect trouvé sur le web, toujours au statut 'a_examiner'. Exige l'URL source "
        "exacte d'où proviennent les coordonnées. N'enregistre que des coordonnées professionnelles "
        "publiées pour être contactées. Ne jamais déduire le pays ou l'origine d'un nom.",
        _obj(
            {
                "organization": _S,
                "first_name": _S,
                "last_name": _S,
                "role": _S,
                "email": _S,
                "phone": _S,
                "city": _S,
                "country_verified": {**_S, "description": "Pays explicitement indiqué par la source, sinon 'non vérifié'."},
                "source_url": _S,
                "method": {**_S, "description": "Ex. 'recherche web + lecture page contact'."},
                "segment": {
                    "type": "string",
                    "enum": [
                        "association_diaspora", "chambre_commerce_club_affaires", "conseil_patrimoine_investissement",
                        "notaire_avocat", "relocation_retour", "entreprise_expatries", "evenement_salon",
                        "media_diaspora", "investisseur_professionnel", "autre",
                    ],
                },
                "interest": {**_S, "description": "Intérêt immobilier confirmé par la source, sinon 'à qualifier'."},
                "score": {"type": "integer", "minimum": 0, "maximum": 100},
                "score_reason": _S,
                "suggested_legal_basis": {
                    "type": "string",
                    "enum": ["interet_legitime_b2b", "a_determiner"],
                    "description": "Suggestion seulement ; la Direction décide.",
                },
                "legal_basis_reason": _S,
                "usage_restrictions": _S,
                "notes": _S,
            },
            ["organization", "source_url", "method", "segment", "score", "score_reason",
             "suggested_legal_basis", "legal_basis_reason"],
        ),
    )
    async def save_lead(args: dict[str, Any]) -> dict[str, Any]:
        email = (args.get("email") or "").strip().lower() or None
        if email and not EMAIL_RE.match(email):
            return _text(f"Adresse e-mail invalide : {email}", error=True)
        if email and email.split("@")[1] in PERSONAL_DOMAINS:
            return _text(
                "Refusé : adresse de messagerie grand public (probablement personnelle). Les règles "
                "interdisent la collecte web d'adresses personnelles. Cherche l'adresse de contact "
                "professionnelle de l'organisation, ou enregistre le prospect sans e-mail.",
                error=True,
            )
        if not str(args["source_url"]).startswith(("http://", "https://")):
            return _text("source_url doit être une URL http(s) exacte.", error=True)
        with db.session(db_path) as conn:
            if email and db.is_suppressed(conn, email):
                return _text("Refusé : cette adresse figure sur la liste d'opposition.", error=True)
            if email:
                dup = conn.execute("SELECT id FROM leads WHERE lower(email) = ?", (email,)).fetchone()
                if dup:
                    return _text(f"Doublon : prospect déjà enregistré (id {dup['id']}).", error=True)
            dup = conn.execute(
                "SELECT id FROM leads WHERE lower(organization) = lower(?) AND source_url = ?",
                (args["organization"], args["source_url"]),
            ).fetchone()
            if dup:
                return _text(f"Doublon : prospect déjà enregistré (id {dup['id']}).", error=True)
            notes = args.get("notes") or ""
            notes = f"Base légale suggérée : {args['legal_basis_reason']}\n{notes}".strip()
            cur = conn.execute(
                """INSERT INTO leads(source_id, first_name, last_name, organization, role, email, phone,
                   city, country_verified, source_url, collected_at, method, segment, interest, score,
                   score_reason, suggested_legal_basis, usage_restrictions, agent_notes, unsubscribe_token)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "agent-web", args.get("first_name"), args.get("last_name"), args["organization"],
                    args.get("role"), email, args.get("phone"), args.get("city"),
                    args.get("country_verified") or "non vérifié", args["source_url"], db.now(),
                    args["method"], args["segment"], args.get("interest") or "à qualifier",
                    int(args["score"]), args["score_reason"], args["suggested_legal_basis"],
                    args.get("usage_restrictions"), notes, db.new_token(),
                ),
            )
            db.audit(conn, "agent", "save_lead", f"lead {cur.lastrowid} {args['organization']}")
        return _text(f"Prospect enregistré (id {cur.lastrowid}), statut 'a_examiner'.")

    @tool(
        "create_email_draft",
        "Crée un brouillon d'e-mail pour un prospect VALIDÉ par la Direction. Le brouillon ne sera "
        "envoyé qu'après approbation humaine. N'écris ni pied de page légal ni lien de désinscription.",
        _obj(
            {
                "lead_id": {"type": "integer"},
                "subject": _S,
                "body": {**_S, "description": "Texte brut, 120 à 200 mots, signé 'L'équipe GCITT BENIN'."},
                "language": {"type": "string", "enum": ["fr", "en", "de", "nl"]},
                "rationale": {**_S, "description": "Angle choisi et élément concret tiré de la source."},
                "sensitive": {"type": "boolean",
                              "description": "true si placement, prêt, rendement, garantie ou engagement."},
            },
            ["lead_id", "subject", "body", "language", "rationale", "sensitive"],
        ),
    )
    async def create_email_draft(args: dict[str, Any]) -> dict[str, Any]:
        with db.session(db_path) as conn:
            lead = conn.execute("SELECT * FROM leads WHERE id = ?", (args["lead_id"],)).fetchone()
            if not lead:
                return _text("Prospect introuvable.", error=True)
            if lead["status"] != "valide":
                return _text("Refusé : ce prospect n'a pas été validé par la Direction.", error=True)
            if not lead["email"]:
                return _text("Refusé : ce prospect n'a pas d'adresse e-mail.", error=True)
            if db.is_suppressed(conn, lead["email"]):
                return _text("Refusé : adresse sur la liste d'opposition.", error=True)
            existing = conn.execute(
                "SELECT id FROM drafts WHERE lead_id = ? AND status IN ('brouillon','approuve')",
                (lead["id"],),
            ).fetchone()
            if existing:
                return _text(f"Un brouillon existe déjà (id {existing['id']}).", error=True)
            cur = conn.execute(
                """INSERT INTO drafts(lead_id, subject, body, language, rationale, sensitive, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (lead["id"], args["subject"].strip(), args["body"].strip(), args["language"],
                 args["rationale"], 1 if args["sensitive"] in (True, "true") else 0, db.now()),
            )
            db.audit(conn, "agent", "create_draft", f"draft {cur.lastrowid} lead {lead['id']}")
        return _text(f"Brouillon {cur.lastrowid} créé, en attente de validation humaine.")

    @tool(
        "save_report",
        "Enregistre le rapport de fin de mission pour la Direction (objectif, moyens, résultats, "
        "limites, risques, décisions attendues).",
        _obj({"mission": _S, "body": _S}, ["mission", "body"]),
    )
    async def save_report(args: dict[str, Any]) -> dict[str, Any]:
        with db.session(db_path) as conn:
            cur = conn.execute(
                "INSERT INTO reports(created_at, mission, body) VALUES (?,?,?)",
                (db.now(), args["mission"], args["body"]),
            )
        return _text(f"Rapport {cur.lastrowid} enregistré.")

    return [list_leads, save_lead, create_email_draft, save_report]


def build_server(db_path: Path | None = None):
    return create_sdk_mcp_server(name=SERVER_NAME, version="1.0.0", tools=build_tools(db_path))


def tool_names(names: list[str]) -> list[str]:
    return [f"mcp__{SERVER_NAME}__{n}" for n in names]
