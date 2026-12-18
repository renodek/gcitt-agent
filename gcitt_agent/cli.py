"""Ligne de commande : python -m gcitt_agent <commande>."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging

from . import agent, db, mailer


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="gcitt_agent", description="Agent de prospection GCITT BENIN")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init-db", help="Crée la base SQLite")
    r = sub.add_parser("research", help="Mission de recherche de prospects")
    r.add_argument("brief")
    r.add_argument("--target", type=int, default=15)
    d = sub.add_parser("draft", help="Rédige les brouillons pour les prospects validés")
    d.add_argument("--limit", type=int, default=10)
    d.add_argument("--instructions", default="")
    s = sub.add_parser("send", help="Envoie les brouillons APPROUVÉS (après validation humaine)")
    s.add_argument("--actor", required=True, help="Nom de la personne qui déclenche l'envoi")
    srv = sub.add_parser("serve", help="Lance le tableau de validation")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8000)
    a = p.parse_args()

    db.init_db()
    if a.cmd == "init-db":
        print("Base prête.")
    elif a.cmd == "research":
        print(asyncio.run(agent.research_leads(a.brief, a.target)))
    elif a.cmd == "draft":
        print(asyncio.run(agent.draft_emails(a.limit, a.instructions)))
    elif a.cmd == "send":
        print(json.dumps(mailer.send_approved(a.actor), ensure_ascii=False, indent=2))
    elif a.cmd == "serve":
        import uvicorn
        uvicorn.run("gcitt_agent.web:app", host=a.host, port=a.port, proxy_headers=True)


if __name__ == "__main__":
    main()
