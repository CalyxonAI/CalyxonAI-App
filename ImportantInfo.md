# CalyxonAI

### VPS System:

- IP: `72.62.17.210`
- HostName: `srv1172911.hstgr.cloud`

ssh root password mRY1xrcLTduv#

### Paths

- Website Frontend Path: `/home/webmain/htdocs/calyxonai.com/`
- Website Backend Path: `/app/web-backend`

## Authentications

- **_VPS Users_**:
  - **root (sudo)**: `mRY1xrcLTduv#`
  - **webmain (for Web Frontend)**: `webmain#main001@calyxonai`
  - **deploy (for App Dev)**: `deploy#main002@calyxonai`

- **_ChatGPT_**: `admin@calyxonai.com` / `N3#FqMhaW1c4v`

- **_Bolt.new_**: `cameron@neoviaglobal.com`/`puTEdKJ2vyv%D`
- **_Auth0_**: ` admin@calyxonai.com` /`&e21u5V5QJd!^`
  - **Client ID**: ft6XpOQJgUlimQCBIWjCMulqHydkYyIu
  - **Client Secret**: QOJ5ezkBF-ijHO3BkQj6Rj7MJ-r3z80t_HiJmFox5aLkMXliJ_uKxbaGJZTzW7Tw

- **_Emails_**:
  - `support@calyxonai.com` / `XEy%9pGhL7YQ7`
  - `admin@calyxonai.com` /
  - `cameron@calyxonai.com` /
  - `info@calyxonai.com` /

- **_CloudPanel (https://72.62.17.210:8443/)_**: `admin` / `mRY1xrcLTduv#`
- **_Staging Site (staging.calyxonai.com)_**: staginguser / stage#web001@calyxonai

- **_APIs_**:

## VPS Terminal Commands

### `ssh {user}@72.62.17.210`

    Connects to VPS System through Terminal, where {user}, is the username.
    Examples: `ssh root@72.62.17.210`

### `sudo systemctl start {service}; sudo systemctl enable {service}`

    Starts and enables a service, where {service} is the service name.
    Examples: `sudo systemctl start xrdp`

### `sudo -u {user} -i`

Change active system user to {user}

---

## Services

    - xrdp
    - postgresql
    - nginx

### Git

```
  git add . # Stage all files
  git commit -m "message"  # Commit with message
  git push # Push into Repo

  git pull # Pull from Repo
```

```
git status                   # see changed files
git add file1 file2          # stage specific files
git add .                    # stage all changes in current dir
git commit -m "short message"  # create a commit
git commit -am "msg"         # shortcut: stage & commit tracked files

# push local branch to remote
git push origin BRANCH_NAME
# push and set upstream (first time)
git push -u origin BRANCH_NAME

git fetch origin             # download refs & objects but don't merge
git pull                     # fetch + merge (default)
git pull --rebase            # fetch + rebase (cleaner history)
# recommended: to always rebase when pulling:
git config --global pull.rebase true

```

### Postgres

Databases:

- productionmain: admin / appuser
- stagedb: admin / appuser
- testdb: admin / devmain

Users:

- postgres:
- admin: `admin#db001@calyxonai`
- appuser: `appuser#db002@calyxonai`
- readonly: `readonly#db003@calyxonai`
- devmain: `devmain#db004@calyxonai`

```
# check status
sudo systemctl status postgresql

# start / stop / restart
sudo systemctl start postgresql
sudo systemctl stop postgresql
sudo systemctl restart postgresql

# become postgres user
sudo -i -u postgres

# open the psql shell
psql
# prompt becomes: postgres=#

\c testdb    #  Connects to testdb;
\q # To exit psql
exit # To exit user

```

---

## Used Ports

### Main System Ports

443 - HTTPS
80 - HTTP
5432 - Postgres

### Backend (for Website)

3000 - Backend Home Page Renderer

## API Endpoints

---

# NOTES

```
python  c:/Sukhendu/UPWORK-WORK/Fiverr-CAM-Python/New_Project-WEB3/App/data/data-extract/Import_PostGreSQL.py`
--host srv1172911.hstgr.cloud `  --db testdb`
--user devmain `  --password "devmain#db004@calyxonai"`
--sslmode disable `  --events data/data-extract/Data/Final_events.jsonl`
--opportunities data/data-extract/Data/Final_opportunities.jsonl `  --feeds data/data-extract/Data/Final_opportunity_feed.jsonl
```

Dear **[First Name]**,

---

Here is your **latest Calyxon AI Opportunity Report for 5th January 2026**, curated based on your selected information categories.

Below, you’ll find the **most relevant partnership and growth opportunities across the Web3 ecosystem**.
Each opportunity links directly to **full context, outreach guidance, and verified source material** inside your **Calyxon AI dashboard**.

---

## 🌐 **Category: Web3 Partnerships & Collaborations**

---

### 🔹 **Opportunity Name:** Lido Finance ↔ Polygon

**Opportunity Type:** _Liquidity Staking · Protocol Partnership_

**Opportunity Heading:**
**Cross-Chain Liquid Staking Expansion**

**Opportunity Summary:**
Polygon’s recent **zkEVM upgrades** unlock strong potential for liquid staking protocols to expand cross-chain offerings, enabling new capital efficiency and yield strategies across Layer 2 ecosystems.

**🔗 Opportunity Link:**
👉 _View full opportunity & outreach guidance_

---

### 🔹 **Opportunity Name:** Chainlink ↔ Avalanche

**Opportunity Type:** _Protocol Integration · Oracle Infrastructure_

**Opportunity Heading:**
**Oracle Infrastructure Expansion for DeFi Growth**

**Opportunity Summary:**
Avalanche’s rapidly expanding DeFi ecosystem is driving increased demand for **secure, high-frequency oracle integrations**, positioning Chainlink as a critical infrastructure partner.

**🔗 Opportunity Link:**
👉 _View full opportunity & outreach guidance_

---

## 💠 **Category: DeFi Protocol Integrations**

---

### 🔹 **Opportunity Name:** Aave ↔ EigenLayer

**Opportunity Type:** _DeFi Integration · Restaking_

**Opportunity Heading:**
**Restaking-Enabled Lending Opportunities**

**Opportunity Summary:**
The growth of **restaking primitives** introduces new integration paths between lending protocols and EigenLayer-secured infrastructure, unlocking shared security and yield optimization opportunities.

**🔗 Opportunity Link:**
👉 _View full opportunity & outreach guidance_

---

If you have any questions or would like help prioritizing opportunities,
your **Calyxon AI dashboard** provides deeper insights, suggested outreach strategies, and real-time updates.

Warm regards,
**Calyxon AI**
_Turning Web3 intelligence into actionable growth_
