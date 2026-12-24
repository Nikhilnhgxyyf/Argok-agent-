# Deploying ARGOS

ARGOS is a **Python Streamlit server** (a long-running process with websockets). It cannot run on static or serverless hosts:

| Host | Works? | Why |
|---|---|---|
| **Netlify** | No | Static files + short functions only. With no `index.html` it answers "Page not found". |
| **Vercel** | No | Serverless functions; no persistent Python process or websocket server for Streamlit. |
| **Streamlit Community Cloud** | Yes (free) | Built for Streamlit apps. See below. |
| Render / Railway / Fly.io / a VPS / Docker | Yes | Run `streamlit run app.py --server.port $PORT --server.address 0.0.0.0`. |
| Your own computer | Yes | `streamlit run app.py` (recommended while testing). |

## Streamlit Community Cloud, step by step

1. Put the project in a **GitHub repository so that `app.py`, `requirements.txt` and the `argos/` folder are at the repository root** (not inside an extra
   outer folder). Include the hidden `.streamlit/` folder (optional) and do **not** commit `.env` or `data/`.
2. share.streamlit.io → *Create app* → pick the repo/branch → **Main file path: `app.py`**.
3. *Advanced settings*: choose **Python 3.11 or 3.12** (ARGOS is tested on 3.11 and 3.13; the newest interpreter can lack prebuilt wheels for some packages).
4. *Secrets* (TOML):
   ```toml
   GEMINI_API_KEY = "your-key"        # optional
   ARGOS_APP_PASSWORD = "choose-a-long-password"
   ```
   ARGOS reads environment variables first, then Streamlit secrets (top-level keys: `GEMINI_API_KEY`, `DATABASE_URL`, `ARGOS_APP_PASSWORD`, ...), then defaults.
   A missing `secrets.toml` is fine.
5. Deploy. If it shows "Error running app", open **Manage app → Logs** and read the first traceback. The usual causes are a wrong main-file path,
   `requirements.txt` not at the repository root, or a package failing to install on the chosen Python version.

## If the target site blocks the crawler

Many sites block automated traffic from cloud servers (HTTP 403, or a "checking your browser" page). Website Intelligence then reports which pages were blocked, scores only
the pages it could read (or none), and stops after a few consecutive blocks. ARGOS does not try to bypass blocks. Audit a domain you own and can allow-list, or run ARGOS
locally from your own network.

## Phones and narrow screens

The sidebar stays the main navigation and starts open. A plain arrow button closes it (top of the sidebar) and the same kind of button at the top-left opens it again.
On phones the sidebar also closes itself after you pick a page, and a compact "Jump to page" selector appears at the top of every page.

## Things to know before making it public

* **No accounts.** Anyone who can open the URL can use your Gemini key's quota and trigger crawls. Either set `ARGOS_APP_PASSWORD` (gate built in) or set the app to
  *private* in Community Cloud sharing settings. Do both for anything you care about.
* **Storage is ephemeral on Community Cloud.** The SQLite file (`data/argos.db`) lives on the container disk and is lost when the app is rebuilt or rebooted.
  Two fixes (do at least one):
  1. **Hosted database.** Create a free PostgreSQL database (Supabase or Neon), copy its *pooled* connection string and add it to Secrets as
     `DATABASE_URL = "postgresql://USER:PASSWORD@HOST:5432/postgres"`. ARGOS creates its tables on first start. Settings → Data shows which database is in use
     (credentials hidden). If the URL is wrong or the database is down, the app says so and stops: it never silently falls back to SQLite.
     The PostgreSQL path was tested against a real PostgreSQL server in the sandbox (not against Supabase itself). libSQL/Turso URLs are accepted but untested.
  2. **Backups.** Settings → Data (and Reports) can export a workspace or all workspaces as a `.json` file and restore it later as a *new* workspace (nothing is
     overwritten). API keys are never stored in the database or in backups.
* **Ollama is not available** on Community Cloud (no local model server). Use Gemini or the *Import answers* tab.
* The website audit blocks private/internal addresses by design, so it can only audit public sites from a hosted instance.
