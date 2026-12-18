import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from gcitt_agent import config, db, mailer, tools, web

AUTH = ("direction", "secret-test")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    s = config.Settings(admin_password="secret-test", smtp_host="smtp.test", mail_from_address="contact@gcitt.com",
                        public_base_url="https://agent.gcitt.com", mail_daily_limit=5)
    for mod in (config, mailer, web):
        monkeypatch.setattr(mod, "settings", s)
    path = tmp_path / "t.db"
    db.init_db(path)
    return path


def call(tool_list, name, args):
    t = next(t for t in tool_list if t.name == name)
    res = asyncio.run(t.handler(args))
    return res.get("is_error", False), res["content"][0]["text"]


LEAD = dict(organization="Association Exemple Bénin Paris", email="contact@exemple-asso.fr",
            source_url="https://exemple-asso.fr/contact", method="web", segment="association_diaspora",
            score=70, score_reason="association active", suggested_legal_basis="interet_legitime_b2b",
            legal_basis_reason="adresse pro publiée")


def test_tool_rules(env):
    t = tools.build_tools(env)
    assert call(t, "save_lead", {**LEAD, "email": "jean.dupont@gmail.com"})[0]  # adresse perso refusée
    err, msg = call(t, "save_lead", LEAD)
    assert not err and "a_examiner" in msg
    assert call(t, "save_lead", LEAD)[0]  # doublon
    # brouillon impossible tant que la Direction n'a pas validé
    err, msg = call(t, "create_email_draft", dict(lead_id=1, subject="s", body="b", language="fr",
                                                  rationale="r", sensitive=False))
    assert err and "validé" in msg


def test_full_flow(env, monkeypatch):
    t = tools.build_tools(env)
    call(t, "save_lead", LEAD)
    c = TestClient(web.create_app(env))
    assert c.get("/").status_code == 401
    assert c.get("/leads", auth=AUTH).status_code == 200
    # validation sans base légale refusée
    assert c.post("/leads/1/review", auth=AUTH, data={"decision": "valide"}).status_code == 400
    assert c.post("/leads/1/review", auth=AUTH, data={"decision": "valide", "legal_basis": "interet_legitime_b2b"},
                  follow_redirects=False).status_code == 303
    err, _ = call(t, "create_email_draft", dict(lead_id=1, subject="Construire au Bénin", body="Bonjour…",
                                                language="fr", rationale="r", sensitive=True))
    assert not err
    assert "sensible" in c.get("/drafts", auth=AUTH).text
    # sujet sensible : validation DG obligatoire
    assert c.post("/drafts/1/review", auth=AUTH, data={"decision": "approuve", "subject": "x", "body": "y"}).status_code == 400
    c.post("/drafts/1/review", auth=AUTH, data={"decision": "approuve", "subject": "Objet", "body": "Corps", "dg": "1"})

    sent = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def starttls(self): pass
        def login(self, *a): pass
        def send_message(self, m): sent.append(m)
        def quit(self): pass

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mailer.time, "sleep", lambda s: None)
    r = c.post("/drafts/send", auth=AUTH, follow_redirects=False)
    assert r.status_code == 303 and len(sent) == 1
    m = sent[0]
    assert m["List-Unsubscribe"].startswith("<https://agent.gcitt.com/desinscription/")
    assert "Corps" in m.get_content() and "ne plus recevoir" in m.get_content()

    csv_text = c.get("/export/mautic.csv", auth=AUTH).text
    assert "contact@exemple-asso.fr" in csv_text

    token = m["List-Unsubscribe"].strip("<>").rsplit("/", 1)[1]
    assert c.post(f"/desinscription/{token}").status_code == 200  # public, sans authentification
    with db.session(env) as conn:
        assert db.is_suppressed(conn, "contact@exemple-asso.fr")
    assert "contact@exemple-asso.fr" not in c.get("/export/mautic.csv", auth=AUTH).text
    assert call(t, "save_lead", {**LEAD, "source_url": "https://autre.fr"})[0]  # opposition respectée


def test_agent_options_build(env):
    from gcitt_agent import agent
    o = agent._options(["WebSearch", "WebFetch"], ["list_leads", "save_lead"], env, 10)
    assert o.tools == ["WebSearch", "WebFetch"] and o.permission_mode == "dontAsk"
    assert "mcp__gcitt__save_lead" in o.allowed_tools
    assert not any("send" in n for n in o.allowed_tools)


def test_playwright_optional(env, monkeypatch):
    from gcitt_agent import agent
    off = agent._options(["WebSearch", "WebFetch"], ["save_lead"], env, 5)
    assert "playwright" not in off.mcp_servers
    monkeypatch.setattr(agent, "settings", config.Settings(playwright_mcp_url="http://playwright-mcp:8931/mcp"))
    on = agent._options(["WebSearch", "WebFetch"], ["save_lead"], env, 5)
    assert on.mcp_servers["playwright"] == {"type": "http", "url": "http://playwright-mcp:8931/mcp"}
    assert "mcp__playwright__browser_snapshot" in on.allowed_tools
    assert not any(t.endswith(("browser_type", "browser_fill_form", "browser_evaluate")) for t in on.allowed_tools)
