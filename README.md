# Agent de prospection GCITT BENIN — « CEO GCITT »

C'est un agent IA construit avec le **Claude Agent SDK**. Il **trouve des prospects** licites, **rédige des e-mails** personnalisés, puis les **envoie uniquement après validation humaine**, depuis un tableau de bord protégé.

## Le circuit, en 3 étapes

```
 1. RECHERCHE (agent)       2. VALIDATION (Direction)          3. ENVOI (humain)
 WebSearch + WebFetch  ──►  Prospect : valider / rejeter  ──►  Bouton « Envoyer les
 save_lead (à examiner)     + choisir la base légale           mails approuvés »
                            Rédaction (agent) ──► Brouillon :   (SMTP, désinscription,
                            relire, corriger, approuver         plafond quotidien)
```

Les garde-fous sont **dans le code**, pas seulement dans les consignes données à l'agent :

| Règle | Où elle est appliquée |
|---|---|
| L'agent n'a aucun outil d'envoi, ni Bash, ni écriture de fichiers | `agent.py` : `tools=[...]` et `permission_mode="dontAsk"` |
| Les prospects arrivent toujours au statut « à examiner » | outil `save_lead` |
| Les adresses de messagerie grand public (gmail, orange.fr…) sont refusées à la collecte | outil `save_lead` |
| Pas de brouillon pour un prospect non validé | outil `create_email_draft` |
| Pas de validation de prospect sans base légale. La base « consentement » exige une preuve | tableau de bord |
| Un sujet sensible (SVI/SCI, prêt, rendement, garantie) exige une validation par la Direction Générale | tableau de bord et `mailer.py` |
| Contrôle final avant chaque envoi : mail approuvé, prospect validé, base légale définie, adresse hors liste d'opposition, plafond quotidien respecté | `mailer.blocking_reason` |
| Lien de désinscription en un clic et en-tête `List-Unsubscribe` | `mailer.py` et page publique `/desinscription/…` |
| Coût maximal par mission | `GCITT_MAX_BUDGET_USD` |
| Journal d'audit de chaque action (qui, quoi, quand) | table `audit` |

La personnalité et les connaissances de l'agent se trouvent dans **`gcitt_agent/system_prompt.md`**. Elles reprennent votre version Paperclip. Mettez ce fichier à jour quand les prix, les cités ou les offres changent, puis redémarrez le service.

## Déploiement sur le VPS (Docker, recommandé)

> **Guide complet de mise en production : [`DEPLOIEMENT.md`](DEPLOIEMENT.md)** (cohabitation avec Paperclip, HTTPS, délivrabilité, recette, sauvegardes, dépannage). Ce qui suit en est le résumé.

Prérequis : un VPS Ubuntu ou Debian, Docker installé, un sous-domaine (par exemple `agent.gcitt.com`) qui pointe vers le VPS, une clé API Anthropic (console.anthropic.com → API Keys) et un compte SMTP sur votre domaine.

```bash
# 1. Copier le projet sur le VPS
scp gcitt-agent.tar.gz user@VPS:/opt/ && ssh user@VPS
cd /opt && tar xzf gcitt-agent.tar.gz && cd gcitt-agent

# 2. Configurer
cp .env.example .env && nano .env          # clé API, mot de passe admin, SMTP, URL publique
chmod 600 .env
mkdir -p data && sudo chown 1000:1000 data

# 3. Lancer
docker compose up -d --build
docker compose logs -f                      # suivre les missions

# 4. HTTPS avec Caddy (certificat automatique)
sudo apt install -y caddy
sudo cp deploy/Caddyfile /etc/caddy/Caddyfile   # remplacez le domaine si besoin
sudo systemctl reload caddy
```

Ouvrez ensuite `https://agent.gcitt.com` et connectez-vous avec `GCITT_ADMIN_USER` / `GCITT_ADMIN_PASSWORD`.

**Navigateur Playwright (facultatif).** Sur le VPS, Paperclip expose un serveur Playwright MCP sur son réseau Docker. L'agent peut s'en servir pour lire les sites que WebFetch restitue mal, par exemple les pages construites en JavaScript. Il a seulement le droit de naviguer, lire une page, cliquer, changer d'onglet et fermer. La saisie, les formulaires et l'exécution de code ne lui sont pas autorisés. Pour l'activer :

```bash
docker network ls                               # repérer le nom du réseau Paperclip
docker ps --format '{{.Names}} {{.Ports}}'      # repérer le conteneur Playwright MCP et son port
# Dans .env :
#   PAPERCLIP_NETWORK=<nom du réseau>
#   PLAYWRIGHT_MCP_URL=http://<conteneur-playwright>:<port>/mcp
docker compose -f docker-compose.yml -f docker-compose.playwright.yml up -d --build
```

Si `PLAYWRIGHT_MCP_URL` reste vide, l'agent fonctionne sans navigateur. Il utilise alors seulement WebSearch et WebFetch.

**Sauvegarde :** `sudo apt install sqlite3`, puis ajoutez au crontab `0 2 * * * /opt/gcitt-agent/deploy/backup.sh`.

**Sans Docker :** créez un environnement virtuel Python 3.10 ou plus récent dans `/opt/gcitt-agent/.venv`, lancez `pip install -r requirements.txt`, puis utilisez `deploy/gcitt-agent.service` (systemd). Le CLI Claude Code est fourni avec le SDK : Node.js n'est pas nécessaire.

## Utilisation en ligne de commande (facultatif)

```bash
docker compose exec gcitt-agent python -m gcitt_agent research "Clubs d'affaires Afrique à Bruxelles" --target 10
docker compose exec gcitt-agent python -m gcitt_agent draft --limit 10
docker compose exec gcitt-agent python -m gcitt_agent send --actor "Nom du validateur"
```

Pour une recherche planifiée chaque lundi, ajoutez une ligne au crontab du VPS. Elle ne fait que trouver des prospects : rien n'est envoyé sans validation.

```
0 7 * * 1 cd /opt/gcitt-agent && docker compose exec -T gcitt-agent python -m gcitt_agent research "…brief…" --target 15
```

## Export vers Mautic

Le menu **Export Mautic** produit un CSV UTF-8. Il ne contient que les prospects validés qui ont une base légale autorisant l'envoi et dont l'adresse n'est pas sur la liste d'opposition. Le fichier reprend les champs recommandés dans vos instructions : source, dates, méthode, score et justification, consentement, restrictions, revue humaine, statut Mautic. L'import dans Mautic et le choix du segment restent une décision de la Direction.

## Tests

```bash
pip install -r requirements.txt pytest && python -m pytest -q
```

## Points à faire valider avant la première campagne

1. **Juridique.** Faites relire par votre conseil la doctrine retenue pour l'« intérêt légitime B2B ». Elle est admise en France (CNIL) pour un message adressé à un professionnel, en lien avec sa fonction, avec un droit d'opposition simple. Elle est plus stricte en Allemagne et au Canada (LCAP), où un consentement est souvent requis.
2. **Délivrabilité.** Configurez SPF, DKIM et DMARC sur le domaine d'envoi. Commencez avec un plafond bas, autour de 20 à 40 mails par jour.
3. **Informations publiques.** Faites vérifier l'ISO, l'historique et les chiffres des cités dans les pièces officielles, comme le demande le dossier interne.
