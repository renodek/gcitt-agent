"""Missions de l'agent, exécutées avec le Claude Agent SDK."""
from __future__ import annotations

import logging
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ResultMessage,
    TextBlock,
    ToolUseBlock,
    query,
)

from . import db
from .config import settings
from .tools import SERVER_NAME, build_server, tool_names

log = logging.getLogger("gcitt.agent")
SYSTEM_PROMPT = (Path(__file__).parent / "system_prompt.md").read_text(encoding="utf-8")
# Outils Playwright autorisés : lecture et navigation seulement.
# Exclus volontairement : saisie (browser_type, browser_fill_form), exécution de code
# (browser_evaluate, browser_run_code), envoi de fichiers, téléchargements.
PLAYWRIGHT_SERVER = "playwright"
PLAYWRIGHT_TOOLS = [
    "browser_navigate", "browser_navigate_back", "browser_snapshot", "browser_wait_for",
    "browser_click", "browser_tabs", "browser_close",
]
WORKDIR = Path(__file__).resolve().parent.parent / "data" / "agent-workdir"


def _options(builtin: list[str], custom: list[str], db_path: Path | None, max_turns: int) -> ClaudeAgentOptions:
    WORKDIR.mkdir(parents=True, exist_ok=True)
    mcp_servers: dict = {SERVER_NAME: build_server(db_path)}
    allowed = builtin + tool_names(custom)
    if settings.playwright_mcp_url and "WebFetch" in builtin:
        # Navigateur réel, pour les sites que WebFetch lit mal (pages en JavaScript).
        mcp_servers[PLAYWRIGHT_SERVER] = {"type": "http", "url": settings.playwright_mcp_url}
        allowed += [f"mcp__{PLAYWRIGHT_SERVER}__{t}" for t in PLAYWRIGHT_TOOLS]
    return ClaudeAgentOptions(
        model=settings.model,
        effort=settings.effort,
        thinking={"type": "adaptive"},
        system_prompt=SYSTEM_PROMPT,
        # Seuls ces outils intégrés existent pour l'agent : ni Bash, ni écriture de fichiers.
        tools=builtin,
        mcp_servers=mcp_servers,
        allowed_tools=allowed,
        # Tout outil non listé ci-dessus est refusé sans demande.
        permission_mode="dontAsk",
        setting_sources=[],
        cwd=str(WORKDIR),
        max_turns=max_turns,
        max_budget_usd=settings.max_budget_usd,
    )


async def _run(prompt: str, options: ClaudeAgentOptions, mission: str, db_path: Path | None) -> str:
    final = ""
    cost = None
    async for message in query(prompt=prompt, options=options):
        if isinstance(message, AssistantMessage):
            for block in message.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    log.info("agent: %s", block.text.strip()[:500])
                elif isinstance(block, ToolUseBlock):
                    log.info("outil: %s %s", block.name, str(block.input)[:200])
        elif isinstance(message, ResultMessage):
            final = message.result or ""
            cost = message.total_cost_usd
            log.info("fin de mission (%s) - tours: %s, coût: %s USD", message.subtype, message.num_turns, cost)
            if message.is_error:
                log.error("mission terminée en erreur : %s", message.errors or message.subtype)
    with db.session(db_path) as conn:
        last = conn.execute(
            "SELECT id FROM reports WHERE mission = ? AND cost_usd IS NULL ORDER BY id DESC LIMIT 1", (mission,)
        ).fetchone()
        if last:
            conn.execute("UPDATE reports SET cost_usd = ? WHERE id = ?", (cost, last["id"]))
        else:  # l'agent n'a pas rendu de rapport : on garde au moins sa réponse finale
            conn.execute(
                "INSERT INTO reports(created_at, mission, body, cost_usd) VALUES (?,?,?,?)",
                (db.now(), mission, final or "(aucune réponse finale)", cost),
            )
        db.audit(conn, "agent", f"mission_{mission}", f"coût {cost} USD")
    return final


async def research_leads(brief: str, target: int = 15, db_path: Path | None = None) -> str:
    prompt = f"""Mission : recherche de prospects.

Brief de la Direction : {brief}

Objectif : jusqu'à {target} prospects nouveaux, pertinents et licites (la qualité prime sur le nombre).
1. Consulte list_leads (status 'tous') pour connaître les prospects existants.
2. Cherche avec WebSearch, vérifie chaque source avec WebFetch (page contact ou page officielle).
3. Enregistre chaque prospect avec save_lead en respectant strictement les règles de licéité.
4. Termine par save_report (mission 'research')."""
    options = _options(["WebSearch", "WebFetch"], ["list_leads", "save_lead", "save_report"], db_path, 80)
    return await _run(prompt, options, "research", db_path)


async def draft_emails(limit: int = 10, instructions: str = "", db_path: Path | None = None) -> str:
    prompt = f"""Mission : rédaction de brouillons d'e-mails.

1. Appelle list_leads avec status 'valide' et without_draft_only true (limit {limit}).
2. Pour chaque prospect retourné (au plus {limit}), relis si utile sa source avec WebFetch pour
   personnaliser, puis crée un brouillon avec create_email_draft.
3. Termine par save_report (mission 'drafts').
{('Consignes complémentaires de la Direction : ' + instructions) if instructions else ''}"""
    options = _options(["WebFetch"], ["list_leads", "create_email_draft", "save_report"], db_path, 60)
    return await _run(prompt, options, "drafts", db_path)
