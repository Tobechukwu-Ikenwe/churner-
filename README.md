# git-audit web

A web UI for git-audit — paste any public GitHub repo URL and get a visual breakdown of commit velocity, file churn, top authors, and stale branches.

## Run locally

```bash
pip install -r requirements.txt
python app.py
# open http://localhost:5000
```

## Deploy to Render (free)

1. Push this folder to a GitHub repo
2. Go to https://render.com and sign up (free)
3. Click **New → Web Service**
4. Connect your GitHub repo
5. Render auto-detects `render.yaml` and configures everything
6. Hit **Deploy** — your app is live in ~2 minutes

## Project structure

```
git_audit_web/
├── app.py           # Flask backend — clones repo, runs git_audit, returns JSON
├── git_audit.py     # The core analysis engine (no changes needed)
├── requirements.txt # Flask + gunicorn
├── render.yaml      # One-click Render deployment config
└── templates/
    └── index.html   # Frontend UI
```

## How it works

1. User pastes a GitHub URL and hits **run audit**
2. Flask clones the repo into a temp directory (`--depth=500` for speed)
3. Calls `git_audit.py --json` and captures the output
4. Returns JSON to the frontend
5. JavaScript renders the charts and stats
6. Temp directory is automatically deleted
