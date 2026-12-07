# Jarvis: a local multi-technology bot powered by GitHub Copilot

Jarvis is a local-first agent harness. You chat with a bot that talks to the technologies under Jarvis (Azure DevOps, Databricks, Teradata, Dynatrace, Palantir Foundry) using **your own** personal access tokens. The language model is **GitHub Copilot**: you sign in with your GitHub account and Jarvis uses your Copilot subscription through the official [Copilot SDK](https://github.com/github/copilot-sdk) (`microsoft-copilot-sdk`).

This repository implements the design in [Agent Harness Design Local Multi-Technology Bot.md](./Agent%20Harness%20Design%20Local%20Multi-Technology%20Bot.md).

**Contributing:** see [CONTRIBUTING.md](CONTRIBUTING.md) for setup, the branch model (`main` ← `release/X.Y.Z` ← `feature/*`), CI and how releases are cut. Changes are listed in [CHANGELOG.md](CHANGELOG.md).

## Demo video

[![Jarvis demo video (4 min): click to watch](docs/media/Jarvis-demo-thumbnail.png)](docs/media/Jarvis-demo.mp4)

**[▶ Watch the 4-minute demo](docs/media/Jarvis-demo.mp4)** (MP4 with voice-over) covers:
- the layout, and chatting with Copilot models
- connections: two Databricks workspaces
- notebooks run on the laptop
- the terminal: approvals and blocked commands
- output files and the live browser
- scheduled jobs and the Inbox
- skills, memory and integrations
- MCP servers and agents
- the audit log

It was recorded in a separate demo profile with sample data.

```
┌──────────── React UI (frontend/) ────────────┐       ┌──────────── FastAPI (backend/) ─────────────┐
│ Activity bar: Chat · Browser · Connections … │  SSE  │ CopilotEngine ── Copilot SDK (mode="empty") │
│ History · Chat (streaming, tool cards)       │ <───> │ ChatService ── ToolExecutor (policy+audit)  │
│ Right pane: the section picked in the bar    │ REST  │ CapabilityRegistry ── Connectors (REST/SQL) │
└──────────────────────────────────────────────┘       │ Keychain · Audit chain · Sandboxes · Skills │
                                                       └─────────────────────────────────────────────┘
```

## Features

| Design section | Implementation |
| --- | --- |
| Copilot as the LLM | `backend/jarvis_bot/llm/`: sign in with the GitHub device flow, a pasted token, or your existing `gh`/Copilot CLI login. Pick any Copilot model per chat. |
| 2. Credential handling | `credentials.py`: secrets go straight into macOS Keychain or Windows Credential Manager (`keyring`). The API is write-only and shows a masked value with Replace and Delete. Secrets are redacted from logs, audit entries, and tool output (`redaction.py`). Azure DevOps and Databricks also support **browser sign-in** (OAuth + PKCE, `auth/browser_oauth.py`) as an alternative to a PAT. |
| 3. Permission policy | `policy.py` + `registry.py`. The risk classes are `read`, `create`, `code-change`, and a narrow `update` class that only two notebook tools may use (see *Notebooks*). There is no delete class, and destructive tools cannot be registered. Create tools must run an exists-check. Create and code-change tools pause for approval in the UI. Code changes are limited to: create branch, commit to a feature branch (never `main`, never deletes), and open a PR. SELECT-only SQL is enforced in `sql_guard.py`. |
| 4. Connectors | `connectors/`: Azure DevOps, Databricks, Teradata, Dynatrace, and Foundry. Each one reads its token from the keychain at call time. The **Jarvis SDK layer** (`jarvis_bot/sdk_layer/`) adds 22 platform SDKs from the Jarvis SDK repo, vendored into `backend/vendor/jarvis_sdk` and exposed as read-only tools (see below). |
| 4a. Audit & sandboxes | `audit.py` is an append-only SQLite log. It is hash-chained, and triggers block UPDATE and DELETE. **Verify integrity** in the UI re-checks the chain. `sandbox.py` gives each chat its own sandbox folder: path traversal is rejected, existing files are never overwritten, and old sandboxes are removed after a retention period. |
| 5. Knowledge layers | Layer 1 is the typed `CapabilityRegistry`, filtered by onboarding status. Layer 2 is the `DataKnowledge` interface; `NullDataKnowledge` is a placeholder for now. |
| 6. Skills | `skills.py`: skills are versioned, support rollback, and are audited. They can only reference registered tools. |
| 7/8. Tech & UI | FastAPI on localhost with a React + Tailwind UI using shadcn-style components, streamed over SSE. |
| Output files | When a script, an analyzer or `sandbox_save_file` creates files, the reply shows an **Output files** card: images (PNG/JPG/SVG…) as previews, other files with **Open**, **Download** and **Show in folder**, plus **Open folder** for the chat's folder. The card is kept with the message. The **Files** tab groups the chat's folder (Outputs, uploads, data from tools, web snapshots, scripts in `tmp/`), shows image thumbnails, hides Jarvis's internal `.jarvis/` files, and has **Open folder**. *Show in folder* uses Finder on macOS, Explorer on Windows, or the default file manager on Linux, and only works inside that chat's folder. API: `POST /api/conversations/{id}/reveal` `{path?}`. |
| Chat organisation | Sidebar: **rename** a chat (⋯ → Rename, or double-click), **pin** it to the top, and group chats in **project folders** (folder button next to *New chat*; ⋯ → Move to project, or drag a chat onto a project). Project menus offer *New chat in project*, *Rename* and *Delete*; deleting a project keeps its chats. Renaming, pinning and moving don't change a chat's activity order. API: `PATCH /api/conversations/{id}` (`title`, `pinned`, `project_id`), `GET/POST /api/projects`, `PATCH/DELETE /api/projects/{id}`. |
| Layout | VS Code–style: a narrow **activity bar** on the far left lists *Chat, Browser, Activity, Files, Notebooks, Terminal, Subagents, Cortex, Inbox, Jobs, Memory, Skills, MCP, Agents, Integrations, Connections*. It is collapsed to icons by default; the **»** button at its bottom shows the names too (remembered in `localStorage`, `jarvis.activityBar.expanded`). Next to it is the chat history, then the chat. Picking a section opens it in a **pane on the far right**; picking it again or choosing *Chat* closes the pane, so the chat keeps its full width. The Inbox shows an unread badge, and the Browser pane opens (wider) by itself when Jarvis starts browsing in the open chat. Files: `ActivityBar.tsx`, `SidePanel.tsx`, `src/lib/sections.ts`. |
| Theme | The **Light / Dark / System** switch in the sidebar header (`src/lib/theme.ts`, `ThemeToggle.tsx`). The choice is saved in `localStorage` (`jarvis.theme`) and applied before first paint, so the page does not flash the wrong theme. **System** follows the OS setting live. |

### Why the bot cannot do destructive things

The policy is enforced in code; the prompt is not relied on:

1. The Copilot SDK client runs in `mode="empty"` and `available_tools` is limited to `custom:*`. The runtime's built-in shell, file-edit, and MCP tools are not exposed, and any other permission request is rejected.
2. Only tools in the registry exist. The registry refuses names that look destructive, create tools without an exists-check, any code-change tool beyond the three allowed ones, and any update tool other than `notebook_edit` (Jarvis's own local notebook files) and `dbx_save_notebook` (always approved by you). Terminal commands go through the command guard (destructive and credential-revealing commands are always blocked) and your approval setting.
3. Every call goes through `ToolExecutor`: argument validation, onboarding check, exists-check, human approval, timeout, redaction, and an audit entry.
4. Tokens should be least-privilege on each platform, and `main` should have branch protection with required reviewers in Azure DevOps.

## Install on a Mac (no Python, Node or terminal needed)

Download `Jarvis-<version>-macos-arm64.dmg` (Apple Silicon) or `…-x86_64.dmg` (Intel), open it, and drag **Jarvis** onto **Applications**. Then open it from Applications:

- **Where it runs:** Jarvis opens in **its own window**, like VS Code, with a Dock icon, Cmd-Tab and the usual menus (Edit, View with zoom, Window). The *Server* menu has *Open in Browser*, *Restart Server*, *Show Logs* and *Open Data Folder*. Closing the window keeps Jarvis running (click the Dock icon to bring it back); **Quit (Cmd-Q) stops the server**. External links open in your browser, and downloads go to `~/Downloads`.
- **"Can't verify the developer" warning:** builds without a Developer ID signature show this the first time. Go to **System Settings → Privacy & Security → Open Anyway**. Builds signed and notarized (see below) open without it.
- **Copilot sign-in:** sign in from the UI. "Use GitHub CLI" works if `gh` is installed (Homebrew paths are picked up). The first start downloads the Copilot runtime, so it needs internet.
- **Your data:** chats, settings and the audit log live in `~/Library/Application Support/Jarvis`, and secrets in the macOS Keychain. Logs are in `~/Library/Logs/Jarvis`.
- **Optional settings:** put `JARVIS_*` lines (see `.env.example`) into `~/Library/Application Support/Jarvis/jarvis.env`, then choose *Restart Server*.
- **Docker Desktop:** not needed, since the code runner uses a local venv and the live browser can use Chrome on this Mac. Install it only for the Docker sandbox or the research crawler.

### Building the installer

```bash
packaging/macos/build.sh                  # Apple Silicon → dist/Jarvis-<version>-macos-arm64.dmg
ARCH=x86_64 packaging/macos/build.sh      # Intel build (on Apple Silicon this needs Rosetta)
```

- **What gets bundled:** a relocatable Python (`python-build-standalone`) with the pinned dependencies from `packaging/macos/requirements-macos.txt`, the backend, the vendored Jarvis SDKs, the built web UI, and a small native Swift app (`packaging/macos/launcher/main.swift`, a window with a WebKit view). All of it goes into `Jarvis.app`, which is then wrapped in a drag-to-install DMG.
- **Requirements:** Xcode Command Line Tools, Node 20 and internet access.
- **Signing:** builds are ad-hoc signed by default. For colleagues, sign and notarize with an Apple Developer ID:

  ```bash
  xcrun notarytool store-credentials jarvis-notary --apple-id you@aa.com --team-id TEAMID   # once
  SIGN_IDENTITY="Developer ID Application: <Org> (TEAMID)" NOTARY_PROFILE=jarvis-notary packaging/macos/build.sh
  ```

- **Updating dependencies:** after changing Python dependencies, refresh the lock file with `backend/.venv/bin/pip freeze | grep -v -E '^-e |^(pytest|pytest-asyncio|pyflakes|iniconfig|pluggy)==' > packaging/macos/requirements-macos.txt`.

## Install on Windows (no Python, Node or admin rights needed)

Run `Jarvis-<version>-windows-x64-setup.exe` and follow the steps. It installs for your Windows account only, to `%LOCALAPPDATA%\Programs\Jarvis` (no administrator rights needed), and adds Start menu and desktop shortcuts, an entry in *Settings → Apps* and an uninstaller.

- **Unsigned installer:** the installer is not code-signed, so Windows SmartScreen may say *"Windows protected your PC"*. Click **More info → Run anyway**, or ask IT to allow or sign it.
- **Where it runs:** Jarvis opens in **its own window** (Microsoft Edge in app mode, with no tabs or address bar) and adds a **tray icon** next to the clock. Right-click the tray icon for *Open Jarvis*, *Open in browser*, *Restart server*, *Show logs*, *Open data folder* and *Quit*. Closing the window keeps Jarvis running; **Quit stops the server**. Starting it again brings the window back.
- **Your data:** chats, settings, notebooks and the audit log live in `%APPDATA%\Jarvis`, and secrets in Windows Credential Manager. Logs are in `%LOCALAPPDATA%\Jarvis\Logs`. Optional settings go in `%APPDATA%\Jarvis\jarvis.env` (`JARVIS_*` lines). Uninstalling keeps all of these; delete them by hand to remove everything.
- **Copilot and CLIs:** sign in to Copilot in the app ("Use GitHub CLI" works if `gh` is installed). `az`, `gh` and `databricks` from your `PATH` work for the Azure/GitHub logins and the Terminal.
- **Differences from macOS:**
  - Windows has no built-in sandbox that works without admin rights. Python code, analyzers and notebook cells that **Jarvis** runs on the laptop run **unsandboxed and need your approval each time**. The approval card shows the code. Cells you run yourself in the Notebooks pane don't ask.
  - Shell scripts in the code runner aren't available; use the Terminal (PowerShell or `cmd`) instead.
  - Docker-based features (code sandbox in Docker mode, live browser container mode) need Docker Desktop.
- **Not tested on real Windows yet:** the installer is cross-built on macOS and has not been run on a Windows machine. Please report what works.

### Building the Windows installer

`packaging/windows/build.sh` runs on macOS or Linux; no Windows machine is needed. It needs `uv`, `makensis` (`brew install uv makensis`) and the backend's Python 3.14 venv.

```bash
packaging/windows/build.sh            # -> dist/Jarvis-<version>-windows-x64-setup.exe (~215 MB)
SKIP_FRONTEND=1 packaging/windows/build.sh   # reuse an existing frontend/dist
```

The script:
1. Bundles Python for Windows (python-build-standalone).
2. Installs the same pinned packages as the macOS app as Windows wheels. `uv` resolves them for Windows, so Windows-only dependencies are included; `uvloop` is left out.
3. Adds `pystray` for the tray icon, plus the app code, the UI and `launcher.py`.
4. Pre-compiles bytecode.
5. Packs everything with NSIS (`installer.nsi`).

## Prerequisites

- Python 3.11+ and Node.js 20+
- A GitHub account with an active **GitHub Copilot** subscription
- The Copilot SDK downloads its native runtime on first use. To pre-fetch it: `backend/.venv/bin/python -m copilot download-runtime`

## Setup

```bash
# Backend
cd backend
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"          # add ,teradata for the Teradata driver
.venv/bin/pip install -r requirements-sdk.txt   # dependencies of the vendored Jarvis SDKs

# Frontend
cd ../frontend
npm install
npm run build                               # outputs frontend/dist, served by the backend

# Run (http://127.0.0.1:8765)
cd ../backend
.venv/bin/jarvis
```

For UI development, run `npm run dev` in `frontend/` (http://localhost:5173 proxies `/api` to the backend).

## Signing in to GitHub Copilot

Click **Sign in** (bottom-left). There are three options:

1. **Sign in with GitHub (device flow, recommended).** Register a GitHub OAuth App once:
   GitHub → Settings → Developer settings → OAuth Apps → *New OAuth App* → enable **Device Flow**. Any homepage and callback URL works, e.g. `http://127.0.0.1:8765`. Then set `JARVIS_GITHUB_CLIENT_ID` to its client ID. Client IDs are public, so there is no secret to manage. Jarvis shows a code, you approve it on github.com, and the resulting `gho_` token is saved in your OS keychain.
2. **Use existing GitHub CLI / Copilot CLI sign-in.** Reuses `gh auth login` or `copilot` credentials. Nothing is stored by Jarvis.
3. **Paste a token.** Use a fine-grained PAT (`github_pat_…`) with the **Copilot Requests** permission, or an OAuth token (`gho_`/`ghu_`). Classic `ghp_` tokens are rejected because Copilot does not accept them.

Sign-in and sign-out are recorded in the audit log. Sign-out stops the Copilot client and removes the token from the keychain.

## Jarvis SDK layer

The platform SDKs from the Jarvis SDK repository (`~/Documents/github/Jarvis`) are vendored into
[backend/vendor/jarvis_sdk](./backend/vendor/jarvis_sdk) and exposed to the bot through a policy layer.

```
sdk_<platform>_methods  ─┐                         ┌─ sdk/<platform>/client.py (vendored, unmodified)
sdk_<platform>_call     ─┴─> ToolExecutor ─> guards ─> worker subprocess ─┘
                             (audit, redaction)        (scrubbed env, cwd = session sandbox, timeout)
```

- **Platforms (22):** Azure DevOps, Databricks, Teradata, Dynatrace, Palantir Foundry, Azure Data Explorer, Alation, Azure Resources, Azure Storage/ADLS, Cognos, Event Hubs, GitHub, Grafana, Lakebase, MongoDB, MongoDB Atlas, Neo4j Aura, Nucleus, Power Automate, Power BI, Snowflake, and Tableau.
  - The first five share the existing Connections card and credentials, including browser sign-in for Databricks.
  - The rest get their own card.
  - `databricks_app_kit`, `coworker`, `copilot_studio`, `drawio`, and `vectorless-rag` are vendored but not exposed. See `NOT_EXPOSED` in `sdk_layer/catalog.py`.
- **Read-only allowlist:** client methods are discovered by parsing the source; nothing is imported in the bot process.
  - A method is exposed only if its name is a read verb (`get_`, `list_`, `search_`, `describe_`, …).
  - It is blocked if its name contains any mutating or sensitive word (`create`, `delete`, `run`, `execute`, `export`, `secret`, `token`, `config`, …).
  - That gives about 360 exposed methods, with about 240 blocked. `sdk_<id>_methods` with `include_blocked=true` shows what was blocked and why.
- **Argument guards:**
  - SQL and WIQL: SELECT only.
  - KQL: no control commands.
  - Cypher: read-only.
  - Mongo pipelines: no `$out`, `$merge`, `$where`, or `$function`.
  - File paths: must be relative to the session sandbox.
  - Arguments are size-limited and checked against the method signature.
- **Isolation:** each call runs `python -m jarvis_bot.sdk_layer.worker` in a separate process.
  - Credentials come from the Keychain and are passed over stdin.
  - Environment variables that could hold secrets are removed, so the SDK can't pick up credentials from the shell.
  - The working directory is the chat's sandbox folder.
  - SDK output is sent to stderr.
  - The process group is killed if the call exceeds `JARVIS_SDK_TIMEOUT_SECONDS`.
  - The worker refuses to run if any `.env` file exists in the vendored tree.
- **Results:** DataFrames, dataclasses, models, iterators, and bytes are converted to JSON and truncated (`JARVIS_SDK_MAX_ITEMS`).

**Dependencies:** `pip install -r backend/requirements-sdk.txt`. A platform with missing packages, or without the `dtctl` executable for Dynatrace, shows as unavailable on its Connections card.

**Re-syncing the SDKs** after changes in the Jarvis repo:
```bash
cd backend && python scripts/sync_jarvis_sdk.py            # or --source /path/to/Jarvis
```
The script copies git-tracked files and untracked, non-ignored files. It never copies `.env` files (only `.env.example`), data or binary files, generated folders (`output/`, `tmp/`, `data/`, …), or files over 1 MB. It records the source commit and any uncommitted files in `vendor/jarvis_sdk/VENDORED.json`. The SDK code itself is copied unmodified. The bot package is named `jarvis_bot`, so the SDK's own `jarvis.core` imports resolve to the vendored copy.

**Adding an SDK platform:** add an `SdkPlatform` entry to `sdk_layer/catalog.py`. It needs the module, client class, config fields (with `source=` when it shares an existing connector), any alternative credential groups, the query dialect, and the required packages. `tests/test_sdk_layer.py` automatically checks that every platform's client can be found and exposes only read methods.

## Capability additions

These nine capabilities follow [Agent Harness New Capability Additions.md](./Agent%20Harness%20New%20Capability%20Additions.md). All of them run under the same policy: read, create, and code changes only through a pull request. Every action they take is written to the hash-chained audit log with **tags** (`chat`, `scheduled`, `external`, `external_agent`, `web`, `config`, `memory`, `plan`, `approved`).

| Capability | Where | Key guardrails (enforced in code) |
| --- | --- | --- |
| **Custom MCP support** | Skills tab → *Custom MCP tools*; `mcp_servers.py` | On import, every tool is classified as read, create, destructive, or unclassified. MCP annotations are only hints, and a destructive hint or name always blocks the tool. Destructive and unclassified tools stay blocked, and all tools start **off** until you approve them. Create tools need confirmation on every call, and code changes can never go through MCP. Output is wrapped as untrusted, the tool is labelled *custom, unverified*, and calls are tagged `external`. Stdio servers run as child processes with only allowlisted environment variables, their own working directory and HOME, and only the secrets you configured, which are kept in the keychain. If a tool's definition changes on refresh, it is disabled again. |
| **User file uploads** | Composer 📎; `uploads.py` | Files are saved to `uploads/` in the session folder and never overwrite existing files. Size and type limits apply (`GET /api/uploads/limits`), and every upload is secret-scanned and audited. The bot reads uploads as **untrusted data**. `ado_commit_to_feature_branch` can commit sandbox files (`sandbox_path`), and **every committed file is secret-scanned**; findings block the commit. `dbx_create_app` creates an empty Databricks App after checking it doesn't already exist, and the code reaches a repo only through a pull request. |
| **Long-term memory** | Memory tab; `memory.py` | The bot can only *propose* a memory, and you confirm it. The harness rejects secrets, raw query data, policy overrides ("skip approvals", "you may delete", …), and text copied from uploads, web pages, MCP, or agent output. Memories are timestamped and sourced, marked stale after 90 days, shown below the rules in the prompt, and every change is audited. |
| **Scheduled jobs & triage** | Jobs and Inbox sections; `jobs.py` | Jobs use a cron schedule (minimum interval 5 minutes) and run only while the app is running and signed in. Runs are headless: anything that needs approval is **queued in the Inbox** and runs only after you approve it there. Each job has limits on runs per day and on Copilot premium requests per day, and pauses itself after N consecutive failures and notifies you. A job can carry a pre-approved plan (a fixed tool list). Runs are tagged `scheduled`. |
| **Answers from the audit log** | `audit_query` / `audit_verify` tools; `audit_tools.py` | Access is read-only, with filters for time, technology, tool, risk, tags, and outcome. Answers cite entries as `[#seq]`, which the UI shows as expandable chips. The bot verifies the chain first when it matters, and says when there is no record. Reading the log is itself audited. |
| **Local code runner (default — no Docker)** | Integrations → *Code runner*; `local_runner.py` | Scripts from `code_run` and analyzers run in a dedicated virtualenv at `<data dir>/code-venv`, created on first use, with pandas, numpy, duckdb, pyarrow, openpyxl, matplotlib and tabulate preinstalled. On macOS every run is wrapped in Apple's built-in sandbox (`sandbox-exec`): **no network**, writes only to that chat's folder, and nothing under your home folder is readable except that folder and the venv (so not other chats, Jarvis's databases, keychains, SSH keys or documents). Runs also get a cleared environment with no tokens, CPU/file-size/time limits, and the chat folder as working directory. More packages come from `code_install_packages` (Jarvis asks and **you approve each install**) or the panel. Only plain PyPI names, optionally version-pinned, are accepted, installed as binary wheels only (`--only-binary=:all:`, so no build scripts run), and every install is audited. Elsewhere there is no built-in OS sandbox, so local runs are refused unless `JARVIS_CODE_ALLOW_UNSANDBOXED=true`. Switch to Docker in the panel or with `JARVIS_CODE_RUNNER=docker`. |
| **Docker code sandbox** (optional) | `code_run` tool; Integrations tab; `code_sandbox.py`, `docker/sandbox` | Each session gets one container with only its own folder mounted at `/work`. The container has **`--network none`**, an empty environment (no tokens), a read-only root filesystem, all capabilities dropped, and CPU, memory, PID, and time limits. Network access is possible only for domains you add to the *code* scope, and then only through the egress proxy. Containers are removed when the conversation is deleted, after sitting idle, when the session folder expires, and on shutdown. The sandbox is for analysis only. |
| **Scripts on the fly & analyzers** | `code_run` (Python, **shell/bash** or DuckDB SQL) and `analyzer_*` tools; Skills tab → *Analyzers*; `code_sandbox.py`, `analyzers.py` | When no tool fits, Jarvis writes a script and runs it in the no-network sandbox on the chat's files (fetching data first with read tools, e.g. into `sdk_results/`). **Every script is saved in the chat's `tmp/` folder** (shown in Files, removed with the chat's session folder). If a script worked and the task looks recurring, Jarvis proposes it in chat: **"Save this script as an analyzer?"** shows the name, description, inputs and the code, all editable. Nothing is saved without your approval. Approved scripts go to the shared **`analyzers/` folder** in the data dir (`<name>/v<N>.<ext>` + `analyzer.json`); saving the same name again adds a version. The script is frozen and secret-scanned at proposal time, SHA-256-checked before every run (edits made outside Jarvis are refused), and saves, dismissals, deletions and runs are audited. Jarvis checks `analyzer_list` before writing new code and reuses analyzers with `analyzer_run` in any chat or scheduled job; inputs arrive as `JARVIS_ARG_<NAME>` environment variables and as JSON in `JARVIS_ARGS`. |
| **Plan then execute** | Plan cards in chat; `plans.py` | `plan_propose` waits for you to approve, reject, or edit the plan; you can remove steps or reword them but not change a step's tool. While a plan is pending, nothing runs. Once approved, **only the tools in the plan run**, and web steps are also held to their domains and page cap. Anything else is blocked and audited, and the bot has to propose an amended plan. By default, code changes, agent handoffs, and web crawls *require* a plan (`JARVIS_PLAN_REQUIRED_FOR`). Read-only work skips planning. |
| **External agent registration** | Integrations tab → *External agents*; `agents.py` | Supported agents are Databricks Genie (Genie Conversation API) and any **A2A** agent (agent card plus JSON-RPC `message/send`). Registration requires your attestation that the agent's credentials are scoped to read, create, or PR-only, and an agent whose description or card mentions updating or deleting data is rejected. Agents start off until approved. Only the question text is sent; it is secret-scanned, and for A2A agents it is also checked against private data from connectors. Answers are untrusted, and calls are tagged `external_agent`. |
| **Managed web browser** | `web_browse` tool; Integrations tab → *Web browsing domains*; `web.py`, `docker/browser`, `docker/proxy` | Pages are crawled with Playwright Chromium, in a fresh container for every crawl, with no cookies, profile, or secrets. The container is on an **internal Docker network** whose only way out is the egress proxy, which enforces the domain allowlist and allows only GET and HEAD for plain HTTP. For HTTPS, the crawler aborts any request that isn't GET or HEAD, and blocks WebSockets, service workers, and downloads. Crawls respect robots.txt and are capped on pages, depth, bytes, and run time. The tool takes only a URL; URLs containing credentials, IP addresses, internal hosts, secrets, or private connector data are rejected. A new domain needs your approval. Each page's text snapshot and screenshot are saved under `web/`, and every page visit is audited (`web`). |

**Live browser: watch Jarvis browse (`browser_*` tools, Browser tab).** For "open docs.python.org and find…" style requests, Jarvis drives a real Chromium that you watch live in the **Browser** pane (activity bar → Browser). The pane opens on the right and widens automatically when Jarvis starts browsing.
- **How Jarvis browses:** it works step by step, like a person. `browser_navigate` opens a page and returns a snapshot of its visible text and its interactive elements, with refs such as `e12 link "Tutorial"`. Jarvis then uses `browser_click` / `browser_type` / `browser_press` / `browser_scroll` / `browser_history` with those refs, and `browser_close` when it's done.
- **Taking over:** click in the live view, type, scroll, use back/forward/reload, or enter a URL in the address bar.
- **Isolation:** each chat gets its own container (`docker/browser/live.py`) with the same hardening as crawls. It is closed after 10 idle minutes (`JARVIS_LIVE_BROWSER_IDLE_SECONDS`), when you or Jarvis close it, or when Jarvis stops. At most 3 run at once (`JARVIS_LIVE_BROWSER_MAX_SESSIONS`); opening another closes the least recently used.
- **Allowed sites:** pages you navigate to must be on the browsing allowlist. When Jarvis (or a link it clicks) heads to a new domain, an approval card appears in chat. A URL you type or a link you click yourself counts as your approval.
- **Page assets:** CSS, scripts, images and fonts may load from any *public* host through the proxy's `live` scope. The proxy resolves every name and refuses private, loopback, link-local and internal addresses, which also blocks DNS rebinding.
- **What doesn't work:** only GET and HEAD are allowed, so logins, form posts and uploads don't work. Jarvis never types into password fields, secrets, or private data from connector results.
- **Trust and audit:** page content is untrusted. The live-browser tools don't need a plan, because every step happens in front of you. Every page visit and every action you take is audited (`web`, `live`); for text you type, only its length is recorded.
- **API:** `GET /api/browser/{chat}` (state), `GET …/frame` (JPEG), `POST …/start`, `POST …/action`, `DELETE …`.

**Signed-in mode for your own systems.** The live browser can also open your **connection sites**, meaning the Foundry, Azure DevOps, Databricks… URLs you configured under Connections. Ask "open our Foundry in your browser and count the data connections".
1. **Sign-in:** Jarvis opens the site. When the SSO page appears (Microsoft Entra, Okta, Ping, Google, Duo, OneLogin; add others with `JARVIS_LIVE_BROWSER_SIGNIN_HOSTS`), the panel asks **you** to sign in there. Click a field and type, or use the masked text box under the view. Jarvis never types on sign-in pages or into password fields. Tell Jarvis in chat when you're done.
2. **Requests:** connection hosts and sign-in providers open without a domain approval. They may receive POST, which SSO needs and which web apps like Foundry use even for reads. PUT, PATCH and DELETE never leave the browser.
3. **Clicks and submits:** before Jarvis clicks or submits anything on a connection site, the element is inspected:
   - anything destructive (*delete, remove, archive, revoke, disable…*) is refused;
   - anything that may create or change data (*save, create, run, submit, share…*) needs your approval in chat;
   - links, tabs and search boxes just work.

   This check is a best-effort guard based on labels, on top of the read/create/PR-only policy. Your own clicks in the panel are not vetted.
4. **Data:** page content from connection sites is treated as **private company data**. Jarvis can type it back into that same system (for example a Foundry search), but never into a public site or URL.
5. **Session:** the signed-in session exists only inside that chat's container. Nothing is saved, and closing the browser, going idle, or stopping Jarvis signs it out.
6. **Limits:** only connection sites with public DNS work; internal-only hosts are refused by the proxy, so use `browser_open` for those.

7. **Company web apps that aren't connections** (for example ServiceNow `aalprod.service-now.com`): when such a site tries to finish your sign-in, the guard stops the POST and the panel asks **"It's our company system — allow sign-in"**. Only you can confirm this (Jarvis cannot), and the site is added to *Your company systems* in the Browser panel, where you can remove it again. From then on the site gets the signed-in rules above, so records like a ServiceNow change request can be **created** through the browser: Jarvis fills the form, and the Submit click needs your approval. **Update/Modify/Delete buttons are refused.** API: `POST/DELETE /api/browser-settings/own-sites`.
8. **Bot protection:** some company sign-in servers are behind bot protection (Akamai, Cloudflare…). For example, AA's `idp.aa.com` answers the automated browser with *Access Denied*. That is the site owner's security control: Jarvis detects it (`blocked_by_site`), says so, and **does not try to get around it**. It uses the connector/SDK tools instead, or `browser_open` so you can do it in your own browser.

**Chrome on this Mac (opt-in).** Some company sign-in pages reject the container's headless browser as a bot. For those, switch the Browser panel's **Run in** to **Chrome on this Mac**.
- **How it runs:** Jarvis starts your installed Chrome/Edge as a normal, visible window with a dedicated Jarvis profile (`<data dir>/live-browser-profile`). It attaches over a local 127.0.0.1 debugging port, the same way VS Code's browser tools and DevTools do, and **nothing is disguised**. You sign in there yourself, including MFA. The panel mirrors the same window, and you can also use the window directly.
- **Sign-ins persist** in that profile until you click **Clear sign-ins**. Only one Chrome session runs at a time; it moves to whichever chat uses it.
- **Guardrails, enforced inside the browser** because there is no container or egress proxy in this mode:
  - **Requests:** GET/HEAD only on public sites, POST only to your connection and sign-in hosts, and PUT/PATCH/DELETE never.
  - **Network:** private, loopback and intranet addresses are refused except your connection hosts, and downloads are denied.
  - **Same as container mode:** the domain approvals, the click vetting on your systems, and the private-data rules.
- **Sign-in hops:** a redirect from a sign-in page to your company's federated sign-in server (for example `login.microsoftonline.com` → `idp.aa.com` → `pfloginapp.cloud.aa.com`) is saved as a sign-in host after your approval. When a script redirect is stopped, the panel shows **Allow and continue**.
- **Setup:** `pip install -e '.[hostbrowser]'` in `backend/`. Optional: `JARVIS_LIVE_BROWSER_MODE=host` as the default, and `JARVIS_LIVE_BROWSER_HOST_BROWSER=/path/to/chrome`.
- **Before you rely on it,** check that your company allows an AI assistant to operate a signed-in browser session. The trade-off is less isolation than the container, in exchange for working with corporate SSO.

**Slow SDK scans.** Some SDK methods walk a whole tenant. For example, Foundry `list_connections` visits every folder and took about 5 minutes here. `sdk_*_call` accepts `timeout_seconds` (up to 900 s) for such calls; the default stays `JARVIS_SDK_TIMEOUT_SECONDS` (120 s), so hung calls still fail fast. List results report the exact `total_items` even when the preview is truncated. The complete result is saved to `sdk_results/` in the chat's session folder (Files tab), where `code_run` can analyse it.

**Opening pages in your own browser (`browser_open`).** The sandboxed browser above is read-only and has no SSO, so it can't reach internal sites. When you ask Jarvis to "take me there" (for example to a Foundry page where you want to add yourself to a list), it hands the URL to **your own browser**, where you are already signed in. Jarvis never sees or controls that page.
- Links to your configured connections (Foundry, Azure DevOps, Databricks, …) open automatically in a new tab. Turn this off with `JARVIS_BROWSER_AUTO_OPEN=false`.
- Any other site is shown as a link card and opens only when you click it. Unknown sites are flagged, and a link that would carry secrets or private connector data to an unknown site is blocked.
- Every hand-off is audited with the `web` tag, and scheduled runs never open anything.

**Docker setup:** start Docker Desktop, then click **Integrations → Sandbox & browser → Prepare**, or run:
```bash
cd backend/docker
docker build -t jarvis-egress-proxy:2 proxy && docker build -t jarvis-sandbox:1 sandbox && docker build -t jarvis-browser:2 browser
```

**Known limits:**
- Stdio MCP servers aren't sandboxed by the operating system; they get a scrubbed environment and their own directory. For stronger isolation, use a `docker run -i …` command as the server command.
- The managed crawler cannot reach sites behind single sign-on. The live browser can, but only for your configured connection sites, after you sign in yourself. On public sites it is GET/HEAD only, and internal-only hosts are out of scope (use `browser_open`).
- Scheduled jobs don't run while Jarvis is closed; runs missed while it was closed are skipped.

## Screenshots and files in chat

Paste a screenshot straight into the message box (Cmd+V / Ctrl+V), drag and drop files onto it, or use the paperclip.
- Pasted images are named `screenshot-<date>-<time>.png` and shown as thumbnails before you send, and in the chat afterwards; click one to open it full size.
- Images (PNG, JPG, GIF, WebP) are sent to Copilot **as images**, so it can read error messages, dashboards or diagrams. Images over 2048 px or 3.5 MB are scaled down first, and at most 10 images go with one message. Every attachment, images included, is also saved in the chat's folder.
- If the clipboard holds text as well as an image (e.g. cells copied from Excel), the text is pasted, as before.
- Allowed file types and the size limit (10 MB) are set by `JARVIS_UPLOAD_MAX_BYTES` and the upload list in `config.py`.

## Notebooks

Jarvis can build Jupyter notebooks for you, and you can edit and run them yourself. Open **Notebooks** in the left bar; when Jarvis creates, edits or runs a notebook in a chat, the pane opens on that notebook by itself.

- **Files:** each notebook is a plain `.ipynb` file in `~/Library/Application Support/Jarvis/notebooks/`, so it also opens in VS Code or Jupyter (⋯ → *Open in VS Code / Jupyter*). A sibling folder `<notebook>/` is its working directory on this laptop. *Remove notebook* moves the file to `notebooks/.trash/`.
- **Cells:** Python, SQL and Markdown. In the pane you can edit cells (saved automatically), change a cell's type, add, move and delete cells, and rename the notebook. **Shift+Enter** runs a cell; **Run all** runs every code cell and stops at the first error. Outputs show text, tables (rebuilt safely; notebook HTML is never injected into the page), charts and errors.
- **Run on this laptop:** a kernel per notebook runs in the same macOS sandbox as the code runner (no network, writes only to the notebook's folder, nothing else in your home folder is readable), using the code environment's libraries (pandas, numpy, duckdb, matplotlib…; more via the approved package install). Variables persist between runs until you choose *Restart kernel* or the kernel has been idle for 30 minutes. SQL cells use DuckDB and can query pandas DataFrames by name; the last SQL result is available as `_sql`. No approval is needed.
- **Run on Databricks:** pick *Run on → Databricks · \<connection\>* and then *Serverless* or a cluster.
  - *Cluster*: cells run one by one through the Command Execution API in an execution context that is kept per notebook, so variables persist like an attached Databricks notebook. A stopped cluster is started only if you tick *Start it when I run* (or approve Jarvis's `start_cluster=true`).
  - *Serverless*: the selected cells run as one job (`runs/submit`) from a small runner notebook that Jarvis keeps at `/Users/<you>/.jarvis/notebook-runs/<notebook>` (replaced on each run); the run link is shown.
  - `spark` and `dbutils` are available; SQL cells are Spark SQL. **Every Databricks run started by Jarvis needs your approval**, and the approval card shows the code. Before anything is sent, code that deletes, overwrites, alters or inserts into existing data (`DELETE`, `DROP`, `UPDATE`, `MERGE`, `INSERT`, `CREATE OR REPLACE`, `.mode("overwrite"/"append")`, `dbutils.fs.rm`, …) is blocked. Write results to **new** tables instead.
- **Workspace copies:** `dbx_import_notebook` copies a workspace notebook into a local one. `dbx_save_notebook` saves a local notebook to the workspace (SQL cells get `%sql`). It creates a new notebook, and replaces an existing one only with `overwrite=true`, which Jarvis uses only after you agreed. Every save is approved by you.
- **Audit:** every notebook tool call is in the audit log; runs you start from the pane are recorded as `notebook_run (UI)`.
- **LLM tools:** `notebook_list`, `notebook_read`, `notebook_create`, `notebook_edit` (update, local only), `notebook_run` (laptop), `dbx_run_notebook`, `dbx_import_notebook`, `dbx_save_notebook` (update, approved). The existing `dbx_create_notebook` still creates a single workspace notebook from source.
- **API:** `GET/POST /api/notebooks`, `GET/PATCH/DELETE /api/notebooks/{id}`, `POST /api/notebooks/{id}/run|stop|restart|clear-outputs|reveal|open`, `PUT /api/notebooks/{id}/target`, `GET /api/notebook-compute`.

## Terminal (runs commands as you)

Jarvis can run commands in a terminal on your computer: Azure CLI, GitHub CLI, Databricks CLI, kubectl/helm, git, file inspection, your own scripts, system checks. Open **Terminal** in the left bar to watch Jarvis's commands and their output live, or type commands yourself. The pane also opens by itself when Jarvis runs a command, unless another pane is open.

- **Runs as you:** your network, your CLI logins (`az login`, `gh auth login`, …) and your files. This is not a sandbox. Each command starts in the chat's own folder (a scratch folder `~/Library/Application Support/Jarvis/terminal` when no chat is open) and runs in a login shell, so your normal `PATH` applies. stdin is closed and pagers and prompts are turned off, so a command that waits for input fails or times out (default 120 s, at most 900 s) instead of hanging. Output is size-limited and known secrets are redacted.
- **Shells:** zsh (or bash) and PowerShell (`pwsh`, `brew install --cask powershell`) on macOS. On Windows, PowerShell and `cmd`. Jarvis picks one with `shell=`, and the pane has a shell selector.
- **Always blocked**, in every approval mode and also for commands you type in the pane:
  - deleting, moving or overwriting files (`rm`, `mv`, `cp -f`, `sed -i`, `find -delete`, `rsync --delete`)
  - changing permissions, stopping processes, `sudo`
  - `az … delete/update/stop/set`, `gh repo delete`, `gh pr merge`, `kubectl delete/apply/scale`, `helm upgrade/uninstall`, `docker rm`, package uninstall/upgrade
  - `git push --force`, pushing to main/master, `git reset --hard`, `git clean`, `git branch -D`
  - SQL that changes data
  - anything that reveals credentials: `gh auth token`, `az account get-access-token`, Key Vault secret values, storage keys, `kubectl get secret -o …`, Keychain (`security … -w`), `env`/`printenv`, `$…TOKEN`, `~/.ssh`, `~/.azure`, `.env` files

  The guard (`jarvis_bot/terminal/guard.py`) parses the line the way the shell would (`;`, `&&`, pipes, `$(…)`, backticks, `bash -c`, `xargs`, `find -exec`, `powershell -Command`, `cmd /c`), so wrapping a command doesn't hide it. Use your own Terminal app if you really need one of these.
- **Approval** (Terminal pane → *Approval*):
  - *Ask me before every command.*
  - *Auto-run read-only commands, ask for others* (default). Read-only means everything in the line is on a known list (`ls`, `cat`, `grep`, `git status/log/diff`, `az … list/show`, `gh … list/view`, `kubectl get/logs`, `databricks … list/get`, `Get-*` …) and nothing writes a file.
  - *Auto-approve* everything that is not blocked.

  The approval card in the chat shows the shell, folder, command and Jarvis's stated purpose. A guard cannot prove what a script (`python x.py`, `make`, `npm run …`) does, which is why those follow your approval setting. In scheduled jobs nobody can approve, so only commands that need no approval run. The switch at the top turns the terminal off for Jarvis entirely.
- **Audit:** every command is in the audit log, Jarvis's as `terminal_run` and yours as `terminal_run (you)`, plus mode changes. The pane's history per chat can be cleared; the audit log keeps its record.
- **API:** `GET /api/terminal?conversation_id=`, `POST /api/terminal/run`, `POST /api/terminal/runs/{id}/stop`, `POST /api/terminal/clear`, `PUT /api/terminal/settings` (`mode`, `enabled`).

## Cortex (your second brain)

Cortex turns the folders that hold your project artifacts into **one wiki that Copilot writes and keeps up to date**, then answers your questions from it. It follows Karpathy's "LLM knowledge base" idea: instead of re-reading raw files on every question (RAG), Jarvis compiles each source once into linked pages and maintains them as files change, so the knowledge builds up over time.

- **Three layers:**
  - **raw:** your folders: one or many, e.g. Documents, a synced SharePoint/OneDrive folder and a network share. Cortex only reads them and never writes, moves or deletes anything there.
  - **wiki:** markdown in Jarvis's data folder (`<data>/cortex/wiki`). It holds `sources/` (one page per file), `topics/`, `entities/` (systems, tables, people, teams), `decisions/` and `answers/`, all linked with `[[folder/page]]` and citing file paths. `index.md` and `log.md` are generated by Jarvis. The folder opens fine in Obsidian or any editor.
  - **schema:** your description of what the knowledge base is about and how to organise it (*Cortex → Settings*). Copilot follows it on every compile.
- **Set up:** open **Cortex** in the left bar, choose your first folder (*Browse…* uses the native dialog), and click *Start Cortex*.
- **More folders:** *Overview → Folders → Add folder*. Every folder feeds the same wiki, so knowledge from different locations is linked together.
  - Each folder gets a short name (from its folder name, or one you choose, e.g. `sharepoint`). Source paths start with it, e.g. `sharepoint/designs/pairing.docx`, so files with the same path in different folders never clash and citations show where a file lives.
  - Folders can't overlap: one can't be inside another.
  - Folders must be inside your home folder or on an external or network drive (`/Volumes/…` on macOS; other drive letters and `\\server\share` on Windows). To allow another location, set `JARVIS_CORTEX_ROOTS` (separate several paths with the OS path separator).
  - A folder that can't be reached right now (unplugged drive, disconnected share) is shown as *not reachable* and skipped. Its files and pages are kept until it is back.
  - Removing a folder stops reading it: its files leave the inventory, its wiki pages stay (the health check lists them), and the folder itself is never touched.
- **Compiling:**
  - Jarvis scans the folder, by default every 5 minutes and on *Scan now*.
  - New and changed files are compiled **one at a time in the background**. Each compile reads the whole file in parts, searches the wiki for related pages, and updates them instead of duplicating them.
  - When the file contradicts what the wiki says, it flags the contradiction.
  - A changed file is recompiled with a list of the pages it fed before, so outdated claims get corrected.
  - The *Overview* tab shows progress, every source and its status; you can pause or resume, and recompile a single file.
- **File types:** Markdown/text/HTML/JSON/YAML, PDF (text layer), Word `.docx`, PowerPoint `.pptx` (with speaker notes), Excel `.xlsx`/CSV, code and Jupyter notebooks, emails `.eml`/`.msg`, and images (PNG/JPG/GIF/WebP, sent to Copilot vision). `node_modules`, `.git`, build folders and similar are skipped (editable), as are files over 25 MB (editable).
- **Ask:** type **`@cortex`** in any chat. The composer suggests it, and *Ask Cortex* in the pane inserts it.
  - Jarvis searches the wiki, reads the relevant pages, and opens the original file for exact wording, numbers or dates.
  - Answers cite wiki pages as clickable `[[links]]`, which open the page in the Cortex pane, along with the file paths.
  - Without the tag, Jarvis still uses Cortex for questions about your projects.
  - To keep a good answer, accept Jarvis's offer to file it: it goes to `answers/` after you approve.
  - Subagents can use Cortex too; give them the *Cortex* technology to limit them to it.
- **Review and undo:** every page write is versioned. *Changes* lists each ingest, health fix, filed answer and revert with coloured diffs. You can mark changes reviewed ("Looks good" or *Mark all reviewed*), or **revert** a change. A revert is refused while newer changes touch the same pages; undo those first. After an ingest is reverted, its file waits for *Recompile*. The Inbox reports each finished batch.
- **Health:**
  - A scheduled check (daily at 07:00 by default) and *Run health check* report broken `[[links]]`, orphan pages, pages without citations, stale pages whose file changed, pages citing files that are gone, failed files, and open contradictions.
  - *Fix with Copilot* repairs links and refreshes stale pages; those fixes also appear under *Changes*.
- **Safety:**
  - Source files are untrusted text, so compile runs use a locked-down Copilot session with **only** the wiki tools (`cortex_search`, `cortex_list_pages`, `cortex_read_page`, `cortex_read_source`, `cortex_write_page`, `cortex_flag_issue`): no connectors, terminal, browser or code runner. The executor enforces this as well.
  - Only compile runs can write wiki pages (`cortex_write_page`, the one allowlisted *update* tool for Jarvis's own files).
  - `cortex_read_source` only opens files in the scanned inventory of your folder.
  - Everything is audited (`cortex_ingest`, `cortex_write_page`, `cortex_revert`, …).
- **Cost:** each file takes a few Copilot requests (about 3–6 in testing). There is no cap; *Overview* shows requests used in the last 24 hours, and *Pause* stops compiling.
- **API:**
  - `GET /api/cortex`, `POST /api/cortex/folders` (`path`, optional `name`), `DELETE /api/cortex/folders/{name}`, `POST /api/cortex/pick-folder`, `PUT /api/cortex/settings`;
  - `POST /api/cortex/scan`, `GET /api/cortex/sources`, `POST /api/cortex/sources/recompile`;
  - `GET /api/cortex/pages`, `GET /api/cortex/page?name=`, `GET /api/cortex/search?q=`;
  - `GET /api/cortex/runs`, `GET /api/cortex/runs/{id}` (with diffs), `POST /api/cortex/runs/{id}/revert|reviewed`, `POST /api/cortex/reviewed`;
  - `GET /api/cortex/issues`, `POST /api/cortex/issues/{id}`, `POST /api/cortex/lint`, `POST /api/cortex/fix`, `POST /api/cortex/reveal`.

## Subagents (a team under Jarvis)

Subagents are reusable specialists that work for Jarvis, for example a *Researcher*, a *Data analyst* and a *Reviewer*. Each has its own **role, instructions, background context, starting prompt, model, tools and memory**. They can ask each other for help and share notes, and you manage them under **Subagents** in the left bar.

- **Creating them:** *Subagents → New*, or ask Jarvis. Jarvis can suggest one with `subagent_propose`, and it is only created after you approve the card in the chat (or in the Inbox for unattended runs). Tools can be limited by technology (e.g. *Notebooks*, *Azure DevOps*) or by tool name; with none selected the subagent may use every tool. Unknown tool names are refused.
- **How work reaches them:**
  - **Delegation from chat:** Jarvis sees your team in its prompt. It uses `subagent_ask` to wait for an answer, `subagent_tell` to run work in the background (the result goes to the Inbox) or `subagent_parallel` (up to 6 at once), then combines the answers and says who did what.
  - **Direct chat:** *Chat* on a subagent card opens a chat with that persona (listed under *Subagent chats* in the sidebar). Approvals appear in that chat as usual.
  - **Run task:** run its starting prompt or a one-off task in the background; the result goes to the Inbox.
  - **Schedule:** an optional cron schedule (at most every 5 minutes) runs the starting prompt unattended.
- **Collaboration:** subagents use the same `subagent_ask/tell/parallel` tools to ask teammates. Every piece of work belongs to a **mission** (one chat, one task you started, or one scheduled run). Each mission has a **team board** (`team_board_post`, `team_board_read`) that every agent working on it sees in its prompt. An agent cannot delegate to itself or hand a task back to whoever asked it.
- **Memory:** private memory per subagent, plus a **team memory** shared by all (agents can opt out). Agents add to either with `subagent_remember`, and you can add or remove notes in the pane (*Details* → Private memory, *Team memory* tab). Exact duplicates are refused, and each memory holds at most 100 notes.
- **Safety and limits:** subagents follow exactly the same policy as Jarvis: read/create only, destructive tools are impossible, and creating things needs approval. Delegated, background and scheduled tasks run unattended, so anything needing approval is **queued in the Inbox** and labelled with the subagent's name, never auto-approved. Further limits:
  - per agent: daily runs and Copilot requests (both default 20/40; the request budget also stops a run mid-way);
  - per mission: delegation depth 3 and 25 tasks;
  - at most 4 top-level tasks run at the same time, plus a 15-minute timeout per task.

  The executor also enforces each agent's tool list, not just the prompt. Each task runs in its own hidden Copilot session; the *Activity* tab shows every task with its prompt, answer, requests used and a link to the session. Everything is in the audit log (`subagent_task`, tool calls tagged `subagent`, configuration changes as `subagent_*`). Tasks that were running when Jarvis quit are marked failed on the next start.
- **API:**
  - `GET/POST /api/subagents`, `GET/PATCH/DELETE /api/subagents/{ref}`, `GET /api/subagents/tools`;
  - `POST /api/subagents/{ref}/status` (`active`/`disabled`; approves a proposal), `POST /api/subagents/{ref}/run`, `POST /api/subagents/{ref}/chat`;
  - `GET /api/subagents/{ref}/tasks`, `GET /api/subagent-tasks/{id}` (with the mission's tasks and messages), `GET /api/subagent-activity`;
  - `GET/POST /api/subagents/{ref|team}/memory`, `DELETE /api/subagent-memory/{id}`.

## Adding connections

The **Connections** tab lists only the connections you have added, not every connector Jarvis supports.

1. Click **Add connection**. A searchable list of connector types appears (Databricks, Azure DevOps, Azure Data Explorer, GitHub, Snowflake, …), showing how many of each you already have.
2. Pick one and give it a name you'll recognise in chat, e.g. *Prod workspace*.
3. The new card opens: fill in its fields or click **Sign in with browser**. The badge turns from *Needs setup* to *Connected*.

You can add **the same connector more than once**, for example two Databricks workspaces or two Azure DevOps organisations. Each connection keeps its own settings, secrets and browser sign-in, under its own keychain namespace. On each card you can:

- **Rename** the connection.
- **Make default**: the ★ connection is used when you don't say which one.
- **Remove** it, which deletes its saved settings, secrets and sign-in tokens.

In chat, name the connection you mean ("list clusters in *Dev workspace*") or compare them ("compare jobs in Prod and Dev"). Every connector tool takes an optional `connection` argument (id or name), and the system prompt lists your connections. A Databricks Genie agent (Agents tab) can also be pinned to a specific Databricks connection.

A connector type you haven't added is unavailable to the bot, even one that needs no setup such as the Azure CLI or `gh` based ones. Add it first. When you upgrade, credentials you had already saved become connections automatically, keeping their existing ids such as `databricks`. Additional connections get ids like `databricks--1a2b3c`.

**API:**

- `GET /api/connection-types` lists the connector types you can add.
- `GET`/`POST /api/connections` lists or adds connections.
- `PATCH /api/connections/{id}` renames a connection (`name`) or makes it the default (`is_default`).
- `DELETE /api/connections/{id}` removes a connection.
- Credentials and browser sign-in use the connection id: `PUT /api/credentials/{id}/{field}` and `POST /api/connections/{id}/oauth/start`.

## Connecting Azure services with the Azure CLI

Azure Data Explorer, Azure Resources, Azure Storage / ADLS and Azure Event Hubs can use your **Azure CLI login**, so no service principal or keys are needed:

1. Install the CLI (`brew install azure-cli`) and sign in once in Terminal: `az login`. The browser opens for SSO/MFA. Check with `az account show`, and pick the subscription with `az account set -s <id>` if needed.
2. In Jarvis → **Connections → Add connection**, add the ones you need. Nothing is required on their cards; they use your Azure CLI login, and the fields below are optional defaults:

| Connection | Fields |
|---|---|
| Azure Data Explorer | Nothing required, and Azure CLI login only. Jarvis finds your clusters (`list_clusters`, via Azure Resource Graph), their databases (`list_databases`) and tables, and runs read-only KQL (`query`), naming the cluster and database on each call. Control commands are refused, and every request is sent with the cluster's `request_readonly` flag. An optional default cluster and database can be set. |
| Azure Resources | Nothing required, and Azure CLI login only. Jarvis searches resources across every subscription you can access (`search_resources` by name, type, resource group or region, and `count_resources_by_type`, via Azure Resource Graph), and lists subscriptions, resource groups and Key Vaults across all of them. Per-subscription calls (VNets, subnets, role assignments) take a subscription ID per request. Secret values are never read. An optional default subscription can be set. |
| Azure Storage / ADLS | Nothing required. Jarvis finds every storage account you can access across your subscriptions (`list_storage_accounts`, via Azure Resource Graph) and reads any of them per request (`account_name`). An optional *Default storage account* can be set. |
| Azure Event Hubs | Nothing required, and Azure CLI login only. Jarvis finds your namespaces (`list_namespaces`, via Azure Resource Graph) and their event hubs (`list_namespace_eventhubs`), and reads details, partitions and lag, naming the namespace and event hub on each call. It looks up the subscription and resource group itself. Connection strings are never read. An optional default namespace and event hub can be set. |

Jarvis calls `az` on every request (the token stays in the CLI's own cache, `~/.azure`), so everything runs with **your** Azure RBAC permissions. When the CLI session expires, run `az login` again. The Mac app finds `az` in Homebrew's paths.

Local fixes to the vendored SDKs (Event Hubs Azure CLI login and namespace discovery, Storage account discovery, ADX discovery, read-only KQL queries and a fixed health check, Azure Resources search across subscriptions) live in `backend/scripts/sdk_patches/` and are re-applied by `scripts/sync_jarvis_sdk.py`.

Azure also needs to let you in. For example, a storage account whose firewall defaults to *Deny* only answers from allowed networks (VPN or private endpoint) and returns `AuthorizationFailure` otherwise. Data-plane reads also need data roles such as *Storage Blob Data Reader*, *Azure Event Hubs Data Receiver* or ADX *Viewer*.

## Connecting GitHub with the GitHub CLI

The GitHub connection uses your **GitHub CLI login** by default, the same `gh` login Jarvis can use for Copilot:

1. Install the CLI (`brew install gh`) and sign in once: `gh auth login`. Check with `gh auth status`.
2. In Jarvis → **Connections → Add connection → GitHub**, leave **Use GitHub CLI login** = `true`. Nothing else is required; *Default organization* is optional.

On every GitHub call Jarvis runs `gh auth token` and passes the token only to that call's isolated SDK worker. The token is never stored, and it's redacted from logs and the audit trail. For GitHub Enterprise Server, set *API base URL* and Jarvis asks `gh` for that host's token (`--hostname`). To use a token instead, set **Use GitHub CLI login** to `false` and paste a fine-grained read-only PAT; a pasted token always wins.

The `gh` token usually has write scopes (`repo`, `workflow`). Jarvis still only exposes read methods (repos, files, branches, commits, PRs, issues, workflow runs), and code changes go through the Azure DevOps pull-request flow only.

## Connecting Azure DevOps and Databricks with the browser

Each technology card in **Connections** has two ways to authenticate. For Azure DevOps and Databricks, you can either paste a personal access token or click **Sign in with browser**.

1. Fill in the non-secret URL first. For Databricks, the workspace URL is required before signing in. For Azure DevOps, the organization URL is needed before tools can run.
2. Click **Sign in with browser**. A tab opens with your normal company login, including SSO and MFA. If pop-ups are blocked, use **Open sign-in page**.
3. After you approve, the browser returns to a one-time listener on `http://localhost:<port>`. Jarvis checks the `state`, exchanges the code using PKCE, and stores the tokens in the OS keychain. The access token never reaches the browser UI or the LLM.
4. Access tokens refresh automatically, and refresh tokens are rotated. If a refresh token is revoked or expires, Jarvis signs you out and asks you to sign in again.

If both a PAT and a browser sign-in exist, **the browser sign-in is used**. **Sign out** removes the stored tokens. Sign-in and sign-out are audited.

| Technology | Identity provider | Default client | Redirect | Notes |
| --- | --- | --- | --- | --- |
| Azure DevOps | Microsoft Entra ID (`login.microsoftonline.com/<tenant>`), scope `499b84ac-1321-427f-aa17-267ca6975798/.default` | Azure CLI public client `04b07795-8ddb-461a-bbee-02f9e1bf7b46` | `http://localhost:<random port>` | The organization must be backed by Entra ID. Access follows your own ADO permissions. To use your own app registration instead, set `JARVIS_ADO_OAUTH_CLIENT_ID` (public client, redirect `http://localhost`, delegated *Azure DevOps → user_impersonation*). Optionally set `JARVIS_ADO_OAUTH_TENANT` to your tenant ID or domain. |
| Databricks | Workspace OIDC (`<workspace>/oidc/v1/authorize`), scope `all-apis offline_access` | `databricks-cli` (built-in public client) | `http://localhost:8020` | Same flow as `databricks auth login`. Port 8020 must be free during sign-in. To use a custom OAuth app, set `JARVIS_DATABRICKS_OAUTH_CLIENT_ID` / `JARVIS_DATABRICKS_OAUTH_PORT`. |

Browser sign-in uses **your** identity, so the bot can do whatever you can do in that system. The harness policy (read / create / PR-only, approvals, no deletes) still applies to every call.

## Configuration (environment variables)

See [.env.example](./.env.example).

| Variable | Default | Purpose |
| --- | --- | --- |
| `JARVIS_GITHUB_CLIENT_ID` | – | OAuth App client ID; enables "Sign in with GitHub" |
| `JARVIS_GITHUB_HOST` | `github.com` | GitHub host for the device flow |
| `JARVIS_DEFAULT_MODEL` | `auto` | Default Copilot model |
| `JARVIS_DATA_DIR` | OS app-data dir (`~/Library/Application Support/Jarvis` on macOS) | Audit DB, app DB, sandboxes, Copilot runtime state |
| `JARVIS_HOST` / `JARVIS_PORT` | `127.0.0.1` / `8765` | Bind address (loopback only) |
| `JARVIS_NOTEBOOK_CELL_TIMEOUT_SECONDS` | `600` | Max run time of one notebook cell on this laptop (the kernel is restarted after it) |
| `JARVIS_NOTEBOOK_DATABRICKS_TIMEOUT_SECONDS` | `1800` | Max time for one Databricks notebook run, including a cluster start |
| `JARVIS_NOTEBOOK_IDLE_MINUTES` | `30` | Shut down an idle notebook's local kernel |
| `JARVIS_TERMINAL_TIMEOUT_SECONDS` | `120` | Default time limit of one terminal command (Jarvis can ask for up to 900) |
| `JARVIS_KEYRING_SERVICE` | `jarvis-bot` | Keychain service name |
| `JARVIS_SANDBOX_RETENTION_DAYS` | `14` | Sandbox cleanup age |
| `JARVIS_CONFIRMATION_TIMEOUT_SECONDS` | `300` | Approval wait before an action is treated as declined |
| `JARVIS_CONNECTOR_TIMEOUT_SECONDS` | `30` | HTTP timeout for connectors |
| `JARVIS_LOG_LEVEL` | `INFO` | Structured JSON log level |
| `JARVIS_ADO_OAUTH_CLIENT_ID` | Azure CLI public client | Entra app used for Azure DevOps browser sign-in |
| `JARVIS_ADO_OAUTH_TENANT` | `organizations` | Entra tenant ID or domain for Azure DevOps sign-in |
| `JARVIS_DATABRICKS_OAUTH_CLIENT_ID` | `databricks-cli` | Databricks OAuth client for browser sign-in |
| `JARVIS_DATABRICKS_OAUTH_PORT` | `8020` | Loopback redirect port registered for the Databricks client |
| `JARVIS_OAUTH_FLOW_TIMEOUT_SECONDS` | `300` | Maximum time to finish a browser sign-in |
| `JARVIS_SDK_ENABLED` | `true` | Expose the vendored Jarvis SDK platforms as tools |
| `JARVIS_SDK_TIMEOUT_SECONDS` | `120` | Hard timeout per SDK call (the worker process is killed) |
| `JARVIS_SDK_MAX_ITEMS` | `200` | Max rows/items returned from one SDK call |
| `JARVIS_PLAN_REQUIRED_FOR` | `code-change,agent,web` | Tool kinds that only run as steps of an approved plan (`code-change`, `create`, `agent`, `web`, `mcp`) |
| `JARVIS_UPLOAD_MAX_BYTES` | `10485760` | Max size per uploaded file |
| `JARVIS_SCHEDULER_TICK_SECONDS` | `20` | Scheduler check interval (`0` disables scheduled runs) |
| `JARVIS_DOCKER_BIN` | `docker` | Docker CLI used for the sandbox and browser |
| `JARVIS_SANDBOX_CPUS` / `JARVIS_SANDBOX_MEMORY` | `1.0` / `1g` | Code sandbox resource limits |
| `JARVIS_SANDBOX_TIMEOUT_SECONDS` / `JARVIS_SANDBOX_IDLE_MINUTES` | `120` / `120` | Max run time; idle time before a sandbox container is removed |
| `JARVIS_BROWSER_MAX_PAGES` / `JARVIS_BROWSER_MAX_DEPTH` / `JARVIS_BROWSER_TIMEOUT_SECONDS` | `20` / `3` / `180` | Crawl caps |
| `JARVIS_BROWSER_AUTO_OPEN` | `true` | Open links to your own connections in your browser automatically (others always need a click) |
| `JARVIS_LIVE_BROWSER_IDLE_SECONDS` / `JARVIS_LIVE_BROWSER_MAX_SESSIONS` | `600` / `3` | Live browser: close after this much inactivity; maximum open at once |
| `JARVIS_CODE_RUNNER` / `JARVIS_CODE_PYTHON` / `JARVIS_CODE_ALLOW_UNSANDBOXED` | `local` / Jarvis's Python / `false` | Where scripts run (`local` venv or `docker`), the Python used to build the venv, and whether to allow unsandboxed local runs on systems without an OS sandbox |
| `JARVIS_LIVE_BROWSER_MODE` / `JARVIS_LIVE_BROWSER_HOST_BROWSER` | `container` / auto-detect | Live browser default mode (`container` or `host` = Chrome on this Mac; the panel can switch it) and the browser to drive in host mode |
| `JARVIS_LIVE_BROWSER_SIGNIN_HOSTS` | *(empty)* | Extra single-sign-on hosts (e.g. a company ADFS) you may sign in on in the live browser |
| `JARVIS_WEB_DEFAULT_DOMAINS` | Microsoft Learn, Databricks, GitHub, Python, and Dynatrace docs | Browser allowlist seeded on first start |
| `JARVIS_MCP_CALL_TIMEOUT_SECONDS` / `JARVIS_AGENT_TIMEOUT_SECONDS` | `120` / `180` | Time limits for MCP tools and agent handoffs |
| `JARVIS_SDK_SOURCE` | `~/Documents/github/Jarvis` | Source repo for `scripts/sync_jarvis_sdk.py` |
| `JARVIS_CORTEX_ROOTS` | (none) | Extra places Cortex folders may live, besides the home folder and external/network drives (separated by `:` on macOS, `;` on Windows) |
| `JARVIS_USER` | OS user | Name recorded in the audit log |

## API

OpenAPI docs are at http://127.0.0.1:8765/docs while the server is running. The main groups are `auth` (Copilot sign-in), `llm` (models), `chat` (conversations and the SSE message stream), `credentials`, `audit`, `files`, `registry`, and `skills`. The API only accepts loopback `Host` headers, and it blocks cross-origin state-changing requests.

## Tests

```bash
cd backend && .venv/bin/pytest -q
cd frontend && npm run typecheck
```

## Adding a connector

1. Create `backend/jarvis_bot/connectors/<tech>.py` that subclasses `Connector`, with `fields` (mark secrets `secret=True`) and `tools()` returning `ToolSpec`s. Use the `read`, `create` (an `exists_check` is required), or `code-change` risk class.
2. Add it to `default_connectors()` in `connectors/__init__.py`.
3. Add tests using `httpx.MockTransport`.

## Deployment & rollback

This build is local-only.

- **Upgrade:** pull the new code, run `pip install -e .` and `npm run build`, then restart `jarvis`. SQLite schemas are created with `IF NOT EXISTS` and are additive.
- **Rollback:** check out the previous version, rebuild, and restart. Data in `JARVIS_DATA_DIR` remains compatible.
- **Back up** `JARVIS_DATA_DIR` before upgrading if the audit history must be kept. Keychain entries are not affected.
- **Skill rollback** happens in the UI (Skills → History → Roll back to vN). It creates a new version, so history is never rewritten.

## Open items (from the design)

- Choose the first production connector for the proof of concept. Azure DevOps is fully wired.
- Decide whether the capability registry is per-user or shared. It is currently per local install.
- Layer 2 data knowledge crawlers are not built yet; the interface is in place.
- External agents: only Genie (platform API) and A2A are supported so far. Other protocols can be added as adapters in `agents.py`.
- Browser: the starting domain allowlist, and whether the company network lets containers reach the open web.
