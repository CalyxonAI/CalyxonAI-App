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
  - **Recovery Code**: 75E64F3J4LNPWM4EQE3JLYKW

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

###

    Sync folders (like staging and production)
    Examples:
    - `rsync -avc --delete --exclude=.well-known staging.calyxonai.com/ calyxonai.com/` (to sync websie staging and production folder)
    - `rsync -av --delete /app-stage /app --exclude **/node_modules --exclude **/__pycache__ --exclude **/.git --exclude data/ --exclude **/.gitignore --exclude **/.env`
      (sync app/backend staging and production)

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
