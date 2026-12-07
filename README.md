# Nexus: a local-first agent harness for any frontier model

Nexus is a chat app that runs on your computer. You bring your own model API keys and your own tokens for the tools it talks to. It works with **Claude, ChatGPT, Gemini, Grok, and local models**. You can connect **as many as you like**, pick any of them per message, or ask several at once and compare the answers.

It implements the design in [docs/SPEC.md](docs/SPEC.md), with one change: the language model is not tied to GitHub Copilot. Any provider works.

```
┌──────────── Web UI (backend/nexus/web) ───────────┐       ┌──────────────── FastAPI (backend/nexus) ───────────────┐
│ Activity bar · chat list · chat · right-hand pane │  SSE  │ ChatService ── agent loop ── ToolExecutor              │
│ Model picker (single or compare)                  │ <───> │   policy · approvals · exists-check · redaction · audit │
└───────────────────────────────────────────────────┘ REST  │ Providers: Anthropic · OpenAI-compatible (GPT/Gemini/   │
                                                            │   Grok/Ollama/…) │ Connectors │ Sandbox │ Keychain       │
                                                            └─────────────────────────────────────────────────────────┘
```

## Quick start

Needs Python 3.11+ (no Node, no build step).

```bash
./run.sh            # creates backend/.venv, installs, starts http://127.0.0.1:8765
```

Open the URL, click **Connect a model**, paste a key, and chat.

Manual setup: `cd backend && python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/nexus`

## Connecting models

**Models** (left bar) → pick a provider → paste the key → **Connect**.

| Provider | Key from | Notes |
| --- | --- | --- |
| Anthropic Claude | console.anthropic.com | Native Messages API |
| OpenAI ChatGPT | platform.openai.com | Chat Completions |
| Google Gemini | aistudio.google.com | Via Google's OpenAI-compatible endpoint |
| xAI Grok | console.x.ai | OpenAI-compatible |
| OpenAI-compatible | optional | Ollama, LM Studio, OpenRouter, Groq, Mistral… set the base URL (default is Ollama at `http://localhost:11434/v1`) |

- **Several at once.** Add each provider (even two of the same kind, e.g. two OpenAI-compatible servers). Models are listed live from each provider's API.
- **Per-message choice.** Switch models mid-chat. The conversation carries over, tool calls included.
- **Compare.** In the model picker, tick *Compare* and select up to 4 models. Your prompt goes to all of them in parallel and the answers appear side by side. Compare mode runs without tools, and the first model's answer is the one that continues the chat.
- **Keys are write-only.** They go into the macOS Keychain / Windows Credential Manager / Secret Service via `keyring`, and only a masked tail is ever shown. If no keychain is available, Nexus falls back to a `0600` file in the data folder and says so in `/api/health`.

## What's built (against the spec)

| Spec section | Where | Status |
| --- | --- | --- |
| LLM provider | `nexus/llm/` | Anthropic native + OpenAI-compatible (OpenAI, Gemini, Grok, local), streaming, tool calling |
| 2. Credentials | `credentials.py`, `redaction.py` | Keychain, write-only API, masked values, secrets redacted from logs, audit and tool output |
| 3. Permission policy | `policy.py`, `registry.py`, `executor.py` | Risk classes `read`, `create`, `code-change`, `execute`; no delete class; destructive names can't register; create tools need an exists-check; approval cards; SELECT-only SQL (`sql_guard.py`) |
| 4. Connectors | `connectors/` | 14 connectors, see the table below |
| 4a. Audit & sandboxes | `audit.py`, `sandbox.py` | Hash-chained SQLite log with UPDATE/DELETE blocked by triggers and a **Verify integrity** button; per-chat folders that reject path traversal and never overwrite |
| 5. Knowledge layer 1 | `registry.py` | Typed capability registry, filtered by what you've connected |
| 6. Skills | `skills.py` | Versioned, rollback creates a new version, can only reference registered tools |
| Terminal | `terminal.py` | Command guard that parses `;`, `&&`, pipes, `$(…)`, backticks, `bash -c`, `xargs`, `find -exec`; blocks destructive and credential-revealing commands in every mode; approval modes: ask / auto read-only / auto |
| Long-term memory | `memory.py` | The assistant can only propose; you confirm. Secrets, data dumps and policy overrides are rejected; stale after 90 days |
| Chat organisation | UI | Rename, pin, project folders, delete |
| Connections | `connections.py` | Add the same connector several times, rename, default ★, remove; secrets per connection |
| UI | `nexus/web/` | Activity bar, history, streaming chat, tool cards, approval cards, light/dark/system theme, no build step |
| Audit answers | `audit_query`, `audit_verify` tools | Read-only, cites `[#seq]` |

### Why the bot can't do destructive things

Enforced in code, not by prompt:

1. Only tools in the registry exist. Names that look destructive, create tools without an exists-check, and any code-change tool beyond the three allowed ones are refused at registration.
2. Every call goes through `ToolExecutor`: argument validation, onboarding check, exists-check, human approval, timeout, redaction, audit entry.
3. Code goes only to feature branches and pull requests (`main`, `master`, `develop`, `release/*` are refused). Committed files are secret-scanned.
4. Terminal commands pass the guard first; unattended runs never auto-approve anything.
5. The API accepts only loopback `Host` headers and rejects cross-origin state-changing requests.

Use least-privilege tokens on each platform, and protect `main` with required reviewers.

## Connectors

All read-only except Azure DevOps, which can also create a branch, commit to a feature branch and open a PR (never main). You can add each one more than once.

| Connector | Auth | What it can do |
| --- | --- | --- |
| Azure DevOps | PAT | Projects, repos, PRs, files; branch / commit / PR on feature branches |
| Databricks | PAT | Clusters, jobs, warehouses, SELECT-only SQL |
| GitHub | PAT | Repos, files, PRs, issues |
| Dynatrace | API token | Problems, metrics |
| **Azure Resources** | `az login` | Search resources across all subscriptions, counts by type, resource groups, Key Vault names |
| **Azure Storage / ADLS** | `az login` | Find accounts, list containers and blobs, read text blobs |
| **Azure Event Hubs** | `az login` | Namespaces, event hubs, partitions, consumer groups |
| **Lakebase** | Postgres user/password | Tables, columns, SELECT-only SQL in a read-only transaction |
| **Alation** | API access token | Data sources, schemas, tables, columns |
| **Grafana** | Service-account token | Dashboards, panels, data sources, alert rules |
| **MongoDB / Atlas** | Connection string | List, find, aggregate; `$out`, `$merge`, `$where`, `$function` refused |
| **Neo4j Aura** | Username/password | Schema and read-only Cypher through the Query API |
| **Power BI** | `az login` or pasted token | Workspaces, datasets, reports, dashboards, refresh history |
| **Teradata** | Username/password | Catalog browsing and SELECT-only SQL |

- **Azure with the CLI:** install it (`brew install azure-cli`) and run `az login` once. Nexus asks `az` for a token on each call, keeps it in memory only, and redacts it. You need the matching Azure roles (for example *Storage Blob Data Reader*), and storage accounts with a closed firewall need VPN or a private endpoint.
- **Database drivers:** `./run.sh` installs them (`pip install -e ".[drivers]"`). Use read-only database users as well; the guards are a second layer, not the only one.
- **Not yet tested against real services.** The connectors are tested against mocked responses, and the SQL, Cypher and Mongo guards against hostile input. Please report what fails with real accounts.

## Not built yet

The spec describes a much larger product. These parts are **not** in this version:

- Packaged installers (macOS `.app`/DMG, Windows `.exe`) and tray/launcher apps
- The 22 vendored platform SDKs: Nexus has 14 native connectors. Foundry, Snowflake, Azure Data Explorer, Cognos, Tableau, Power Automate, MongoDB Atlas admin and Nucleus are not built
- Browser sign-in (OAuth + PKCE) for Azure DevOps and Databricks; connections use tokens
- Notebooks, Cortex wiki, subagents, scheduled jobs + Inbox, plan-then-execute, custom MCP servers, external agent registration, Docker sandbox, managed/live web browser, file uploads and image input
- Local code runner

The connector, registry and executor interfaces are the extension points for these.

## Adding a connector

1. Create `backend/nexus/connectors/<tech>.py` with a `CONNECTOR = ConnectorType(...)`: its fields (mark secrets `secret=True`) and `ToolSpec`s with a risk class. Use `connectors/http.py` for requests.
2. List the module in `connectors/__init__.py`.
3. Test it with `httpx.MockTransport` (see `tests/test_app.py`).

## Configuration

See [.env.example](.env.example). Defaults: data in `~/Library/Application Support/Nexus` (macOS), `%APPDATA%\Nexus` (Windows) or `~/.local/share/nexus`; server on `127.0.0.1:8765`. API docs at `/docs`.

## Tests

```bash
cd backend && .venv/bin/pytest -q
```

Covers the policy, SQL and terminal guards, audit chain tampering, sandbox, both provider wire formats (mocked streams), the agent loop with approvals, multi-model compare, model switching, the Azure DevOps branch flow, and the API.
