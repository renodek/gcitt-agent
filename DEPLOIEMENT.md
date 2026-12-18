# Mise en production — Agent de prospection GCITT BENIN

Ce guide décrit toutes les étapes de mise en production sur le VPS, dans l'ordre. Comptez environ une heure, plus le délai de propagation DNS. Les commandes se lancent sur le VPS, en SSH, avec un utilisateur qui a les droits `sudo`.

> **Principe à garder en tête :** l'agent ne peut rien envoyer seul. Il trouve des prospects et rédige des brouillons. Seule une personne connectée au tableau de bord valide et déclenche l'envoi.

---

## 0. Ce qu'il faut avoir sous la main

| Élément | Où l'obtenir | Utilisé pour |
|---|---|---|
| Accès SSH au VPS (Ubuntu 22.04/24.04 ou Debian 12) | Hébergeur | Tout |
| Sous-domaine, ex. `agent.gcitt.com` | Gestionnaire DNS de gcitt.com | Tableau de bord en HTTPS et liens de désinscription |
| Clé API Anthropic | console.anthropic.com → *API Keys* (avec une limite de dépense mensuelle) | Faire fonctionner l'agent |
| Compte SMTP sur votre domaine, ex. `contact@gcitt.com` | Votre fournisseur de messagerie (Google Workspace, Zoho, OVH, Brevo…) | Envoi des mails |
| Adresse postale légale de GCITT BENIN SA | Direction | Pied de page obligatoire des mails |
| Mot de passe long pour le tableau de bord | Gestionnaire de mots de passe | Accès de la Direction |

---

## 1. Vérifier la cohabitation avec Paperclip

Paperclip tourne déjà sur ce VPS. Avant d'installer quoi que ce soit, vérifiez trois points pour ne rien casser.

```bash
# a) Le port 8000 est-il déjà pris ? (l'agent l'utilise en local)
sudo ss -ltnp | grep ':8000 ' || echo "8000 libre"

# b) Un serveur web occupe-t-il déjà les ports 80/443 ? (Caddy, Nginx, Traefik…)
sudo ss -ltnp | grep -E ':(80|443) '

# c) Le nom du réseau Docker de Paperclip et le conteneur Playwright MCP
docker network ls
docker ps --format 'table {{.Names}}\t{{.Ports}}\t{{.Networks}}'
```

Notez les résultats :
- **Si le port 8000 est pris**, choisissez un autre port, par exemple 8010. Remplacez `127.0.0.1:8000:8000` par `127.0.0.1:8010:8000` dans `docker-compose.yml`, et utilisez 8010 à l'étape 6.
- **Si un serveur web écoute déjà sur 80/443**, n'installez pas Caddy à l'étape 6. Ajoutez seulement un bloc pour `agent.gcitt.com` dans la configuration existante (voir 6-B).
- **Notez le nom du réseau Paperclip** (par exemple `paperclip_default`) **et l'adresse du conteneur Playwright MCP** (nom et port), pour l'étape 4.

---

## 2. Préparer le serveur

```bash
# Mises à jour et outils
sudo apt update && sudo apt -y upgrade
sudo apt install -y ca-certificates curl sqlite3 ufw

# Docker (ignorer si `docker --version` répond déjà, ce qui est probable avec Paperclip)
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER && newgrp docker

# Pare-feu : SSH + web uniquement. L'agent n'est jamais exposé directement.
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw --force enable
sudo ufw status
```

> Si `ufw` était déjà configuré pour Paperclip, vérifiez seulement que 80 et 443 sont ouverts. Ne réinitialisez pas les règles.

---

## 3. Installer le projet

Depuis votre ordinateur :

```bash
scp gcitt-agent.tar.gz utilisateur@IP_DU_VPS:/tmp/
```

Puis, sur le VPS :

```bash
sudo mkdir -p /opt && cd /opt
sudo tar xzf /tmp/gcitt-agent.tar.gz
sudo chown -R $USER:$USER /opt/gcitt-agent
cd /opt/gcitt-agent
mkdir -p data backups
sudo chown 1000:1000 data          # le conteneur tourne avec l'utilisateur non-root 1000
```

---

## 4. Configurer le fichier `.env`

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

| Variable | Valeur à mettre | Remarque |
|---|---|---|
| `ANTHROPIC_API_KEY` | `sk-ant-…` | Ne la partagez jamais et ne la versionnez pas |
| `GCITT_MODEL` | `claude-opus-5-5` | Modèle par défaut |
| `GCITT_EFFORT` | `high` | `medium` pour réduire les coûts |
| `GCITT_MAX_BUDGET_USD` | `5` | Plafond de dépense **par mission** |
| `GCITT_DB_PATH` | `/data/gcitt.db` | Ne pas changer avec Docker |
| `GCITT_ADMIN_USER` | `direction` | Identifiant du tableau de bord |
| `GCITT_ADMIN_PASSWORD` | 20 caractères ou plus | Générer avec `openssl rand -base64 24` |
| `GCITT_PUBLIC_BASE_URL` | `https://agent.gcitt.com` | **Sans** barre oblique finale. Sert aux liens de désinscription |
| `SMTP_HOST` / `SMTP_PORT` | Selon le fournisseur, souvent port 587 | |
| `SMTP_USER` / `SMTP_PASSWORD` | Compte d'envoi | Avec Google Workspace : un « mot de passe d'application » |
| `SMTP_STARTTLS` | `true` | |
| `MAIL_FROM_NAME` | `GCITT BENIN` | |
| `MAIL_FROM_ADDRESS` / `MAIL_REPLY_TO` | `contact@gcitt.com` | Une boîte réellement lue : les réponses arrivent là |
| `MAIL_DAILY_LIMIT` | `20` au début | À augmenter progressivement (étape 9) |
| `MAIL_POSTAL_ADDRESS` | Adresse légale complète | Obligatoire dans chaque mail commercial |
| `PLAYWRIGHT_MCP_URL` | `http://<conteneur>:<port>/mcp` | Facultatif (voir l'étape 1-c). Laisser vide pour désactiver |
| `PAPERCLIP_NETWORK` | ex. `paperclip_default` | Seulement si Playwright est activé |

---

## 5. Lancer l'application

**Sans Playwright :**
```bash
docker compose up -d --build
```

**Avec le Playwright MCP de Paperclip :**
```bash
docker compose -f docker-compose.yml -f docker-compose.playwright.yml up -d --build
```

Vérifications :
```bash
docker compose ps                                   # état « running »
curl -s http://127.0.0.1:8000/healthz               # → {"ok":true}
docker compose logs --tail 50 gcitt-agent

# Avec Playwright : le conteneur joint-il bien le serveur ?
docker compose exec gcitt-agent python -c "import urllib.request,os;u=os.environ['PLAYWRIGHT_MCP_URL'];print(u);urllib.request.urlopen(u,timeout=5)" \
  || echo "Une réponse HTTP 4xx est normale (le serveur MCP attend une requête MCP). Une erreur de résolution de nom ou de connexion ne l'est pas."
```

> **Pour la suite de ce guide :** si vous avez activé Playwright, ajoutez `-f docker-compose.yml -f docker-compose.playwright.yml` à toutes les commandes `docker compose`. Sinon, au prochain `up -d`, le conteneur repartirait sans accès au réseau Paperclip. Pour simplifier, ajoutez dans `.env` : `COMPOSE_FILE=docker-compose.yml:docker-compose.playwright.yml`. Les commandes `docker compose` utiliseront alors toujours les deux fichiers.

---

## 6. Rendre le tableau de bord accessible en HTTPS

**DNS :** créez un enregistrement `A` pour `agent` qui pointe vers l'IP du VPS. Vérifiez avec `dig +short agent.gcitt.com`.

### 6-A. Aucun serveur web sur 80/443 → installer Caddy

```bash
sudo apt install -y caddy
sudo cp /opt/gcitt-agent/deploy/Caddyfile /etc/caddy/Caddyfile
sudo nano /etc/caddy/Caddyfile        # vérifier le domaine (et le port si vous avez changé 8000)
sudo systemctl reload caddy
```

### 6-B. Un serveur web existe déjà (Nginx ou Caddy de Paperclip)

N'installez pas de second serveur web. Ajoutez un hôte virtuel :

- **Caddy existant :** ajoutez le bloc de `deploy/Caddyfile` au Caddyfile en place, puis lancez `sudo systemctl reload caddy`.
- **Nginx existant :**
  ```nginx
  server {
      server_name agent.gcitt.com;
      location / {
          proxy_pass http://127.0.0.1:8000;
          proxy_set_header Host $host;
          proxy_set_header X-Forwarded-Proto $scheme;
          proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
          proxy_read_timeout 120s;
      }
  }
  ```
  Ensuite : `sudo nginx -t && sudo systemctl reload nginx && sudo certbot --nginx -d agent.gcitt.com`.

**Test :** ouvrez `https://agent.gcitt.com`. Le navigateur doit demander l'identifiant et le mot de passe.

---

## 7. Configurer la délivrabilité des mails (avant tout envoi)

Sans ces trois enregistrements DNS, les mails partiront en spam et le domaine gcitt.com risque d'être pénalisé.

| Enregistrement | Où | Exemple |
|---|---|---|
| **SPF** (TXT sur `gcitt.com`) | DNS | `v=spf1 include:<domaine fourni par votre prestataire SMTP> ~all`. Un seul enregistrement SPF par domaine : fusionnez avec l'existant |
| **DKIM** (TXT ou CNAME) | Fourni par le prestataire SMTP | Copier exactement la valeur donnée |
| **DMARC** (TXT sur `_dmarc.gcitt.com`) | DNS | `v=DMARC1; p=none; rua=mailto:dmarc@gcitt.com`. Passer ensuite à `p=quarantine` |

Vérification : envoyez un mail de test (étape 8) vers l'adresse donnée par https://www.mail-tester.com. Visez une note d'au moins 9/10.

---

## 8. Recette : premier essai de bout en bout

### 8.1 Envoi de test vers une adresse interne

Créez un prospect de test avec **votre propre adresse professionnelle** pour vérifier le SMTP, le pied de page et la désinscription sans toucher de vrais prospects :

```bash
docker compose exec gcitt-agent python - <<'EOF'
from gcitt_agent import db
db.init_db()
with db.session() as c:
    cur = c.execute("""INSERT INTO leads(source_id, organization, email, source_url, collected_at, method,
        segment, score, score_reason, legal_basis, status, reviewed_by, reviewed_at, unsubscribe_token)
        VALUES ('test','GCITT TEST','VOTRE-ADRESSE@gcitt.com','https://gcitt.com',?, 'test interne',
        'autre', 0, 'test', 'relation_existante', 'valide', 'installation', ?, ?)""",
        (db.now(), db.now(), db.new_token()))
    c.execute("""INSERT INTO drafts(lead_id, subject, body, language, rationale, created_at)
        VALUES (?, 'Test GCITT', 'Ceci est un message de test.\n\nL''équipe GCITT BENIN', 'fr', 'test', ?)""",
        (cur.lastrowid, db.now()))
print("ok")
EOF
```

Dans le tableau de bord :
1. **Brouillons** → approuvez le brouillon « Test GCITT ».
2. **Tableau de bord** → cliquez sur **Envoyer les mails approuvés**.
3. Vérifiez la réception : expéditeur, objet, pied de page avec l'adresse postale, lien de désinscription.
4. Cliquez sur le lien de désinscription, confirmez, puis vérifiez que l'adresse figure dans la liste d'opposition. Le prospect de test ne peut plus recevoir de mail.

### 8.2 Première mission réelle, de petite taille

1. Tableau de bord → **Rechercher des prospects**, avec un brief précis et un **nombre visé de 3**.
2. Suivez le travail avec `docker compose logs -f gcitt-agent`.
3. Contrôlez le rapport de mission : coût, sources et limites.
4. Examinez les 3 prospects : la source est-elle réelle, l'adresse professionnelle, la base légale justifiée ? Validez-en un ou deux.
5. Lancez **Rédiger les mails** avec la limite 2. Relisez attentivement le ton, les faits cités et l'absence de promesses.
6. **N'envoyez pas tout de suite.** Faites relire les premiers brouillons par la Direction.

Si ces essais sont satisfaisants, passez à la checklist de l'étape 10.

---

## 9. Exploitation courante

### Sauvegardes
```bash
crontab -e
# Ajouter :
0 2 * * * /opt/gcitt-agent/deploy/backup.sh >> /opt/gcitt-agent/backups/backup.log 2>&1
```
Copiez aussi régulièrement le dossier `backups/` hors du VPS (stockage objet, autre serveur).

**Restaurer une sauvegarde :**
```bash
cd /opt/gcitt-agent && docker compose stop
cp backups/gcitt-AAAA-MM-JJ.db data/gcitt.db && sudo chown 1000:1000 data/gcitt.db
rm -f data/gcitt.db-wal data/gcitt.db-shm
docker compose start
```

### Recherche planifiée (facultatif)
La planification ne fait que **chercher** des prospects. Rien n'est envoyé.
```bash
crontab -e
# Chaque lundi à 7 h :
0 7 * * 1 cd /opt/gcitt-agent && docker compose exec -T gcitt-agent python -m gcitt_agent research "…brief…" --target 15 >> /opt/gcitt-agent/backups/missions.log 2>&1
```

### Montée en charge des envois
| Semaine | `MAIL_DAILY_LIMIT` |
|---|---|
| 1 | 20 |
| 2 | 40 |
| 3 et suivantes | 60 à 100, si le taux de plaintes reste sous 0,1 % et les rebonds sous 3 % |

Après chaque modification du `.env` : `docker compose up -d`.

### Mise à jour du code ou de la personnalité de l'agent
```bash
cd /opt/gcitt-agent
./deploy/backup.sh                                  # sauvegarde avant toute mise à jour
# remplacer les fichiers (nouvelle archive ou modification de gcitt_agent/system_prompt.md)
docker compose up -d --build
curl -s http://127.0.0.1:8000/healthz
```
Pour **revenir en arrière** : remettez les anciens fichiers, puis lancez `docker compose up -d --build`. La base de données n'est pas touchée par une mise à jour du code.

### Surveillance
- Logs : `docker compose logs --since 24h gcitt-agent`
- Coûts : le montant de chaque mission figure dans **Rapports**. Suivez aussi console.anthropic.com → *Usage*, et fixez une limite mensuelle.
- Disque : `df -h /opt`
- Boîte `contact@gcitt.com` : traitez les réponses et les demandes d'opposition. Ajoutez celles reçues par un autre canal (téléphone, WhatsApp) dans **Liste d'opposition** sur le tableau de bord.

---

## 10. Checklist avant la première vraie campagne

- [ ] HTTPS en place, l'accès sans mot de passe est refusé (HTTP 401)
- [ ] `.env` en `chmod 600`, mot de passe de 20 caractères ou plus, clé API avec limite de dépense
- [ ] SPF, DKIM et DMARC en place, note mail-tester d'au moins 9/10
- [ ] Test interne de l'étape 8.1 réussi, désinscription comprise
- [ ] `MAIL_POSTAL_ADDRESS` exacte, `MAIL_REPLY_TO` relevée chaque jour
- [ ] Doctrine « intérêt légitime B2B » relue par votre conseil, en particulier pour les envois vers l'Allemagne et le Canada
- [ ] Faits publics vérifiés : ISO, historique depuis 2008, chiffres des cités (voir `gcitt_agent/system_prompt.md`)
- [ ] Sauvegarde quotidienne active et une restauration testée une fois
- [ ] Une personne désignée relit et valide les prospects et les brouillons
- [ ] `MAIL_DAILY_LIMIT` à 20 pour la première semaine

---

## 11. Dépannage

| Symptôme | Cause probable | Solution |
|---|---|---|
| `curl /healthz` ne répond pas | Conteneur arrêté | `docker compose ps`, puis `docker compose logs gcitt-agent` |
| 502 via le domaine | Mauvais port dans Caddy/Nginx | Vérifier qu'il correspond au port publié dans `docker-compose.yml` |
| « Permission denied » sur `/data/gcitt.db` | Mauvais propriétaire du dossier | `sudo chown -R 1000:1000 /opt/gcitt-agent/data` |
| Mission terminée immédiatement en erreur | Clé API absente ou invalide, ou crédit épuisé | Vérifier `ANTHROPIC_API_KEY` et la console Anthropic |
| Rapport « budget dépassé » | `GCITT_MAX_BUDGET_USD` atteint | Réduire le nombre visé ou augmenter le plafond |
| `network paperclip_default not found` | Nom de réseau incorrect | `docker network ls`, puis corriger `PAPERCLIP_NETWORK` |
| L'agent n'utilise jamais `browser_*` | `PLAYWRIGHT_MCP_URL` vide ou injoignable | Étape 5. Normal si WebFetch suffit |
| « Envoi impossible : SMTP non configuré » | Variables SMTP vides | Compléter `.env`, puis `docker compose up -d` |
| `SMTPAuthenticationError` | Mot de passe refusé | Mot de passe d'application ou accès SMTP à activer chez le fournisseur |
| Mails bloqués « base légale non déterminée » | Prospect validé sans base légale | Choisir la base dans **Prospects**, puis approuver de nouveau |
| Mails reçus en spam | SPF, DKIM ou DMARC manquant | Étape 7 |
| « Une mission est déjà en cours » | Une seule mission à la fois | Attendre la fin (voir les logs) |

---

## Annexe : fichiers du projet

| Fichier | Rôle |
|---|---|
| `gcitt_agent/system_prompt.md` | Personnalité, connaissances et règles de l'agent : **à tenir à jour** |
| `gcitt_agent/agent.py` | Missions (recherche, rédaction) et outils autorisés |
| `gcitt_agent/tools.py` | Outils métier et garde-fous (enregistrement, brouillons) |
| `gcitt_agent/mailer.py` | Envoi SMTP et contrôles finaux |
| `gcitt_agent/web.py` | Tableau de bord, désinscription, export Mautic |
| `docker-compose.yml` / `docker-compose.playwright.yml` | Lancement, avec ou sans le réseau Paperclip |
| `deploy/` | Caddy, systemd (variante sans Docker), sauvegarde |
| `data/gcitt.db` | Base de données (prospects, mails, opposition, audit) : **à sauvegarder** |
