# LLMOps Studio

> Part of **[LLMOps Studio](https://github.com/LLMOps-Studio/llmops-platform)**: an on-prem station that measures LLM reliability with statistics and blocks bad releases in CI.

**The control plane: teams, an agent registry with immutable versions, and release gates that block a bad agent version before production.**

> **Language note.** This README uses ASD-STE100 Simplified Technical English: short sentences, active voice, one meaning for each word.

![LLMOps Studio Canvas](docs/workflow-studio.png "LLMOps Studio workflow canvas")

## Contents

- [Highlights](#highlights)
- [Role in LLMOps Studio](#role-in-llmops-studio)
- [Quick start](#quick-start)
- [Sign-in and access](#sign-in-and-access)
- [Agent registry](#agent-registry)
- [Release gates](#release-gates)
- [CLI: llmops gate](#cli-llmops-gate)
- [GitHub Action](#github-action)
- [Run execution](#run-execution)
- [API](#api)
- [Configuration](#configuration)
- [Old DAG engine](#old-dag-engine)
- [Tests](#tests)
- [Known limitations](#known-limitations)
- [License](#license)

## Highlights

| Area | Function |
|---|---|
| Sign-in | argon2id passwords. Browser session in an httpOnly cookie with CSRF protection. API keys for CI and scripts. |
| Access | Team roles `viewer`, `engineer` and `lead` in `roles.yaml`. Platform admins. An audit log of all changes. |
| Agent registry | Each version is immutable and has a content hash of model, prompt, tools and params. Stages: `dev`, `candidate`, `production`, `retired`. |
| Release gates | A suite runs the agent version on a dataset and compares the result with the production version. The verdict is `PASS`, `FAIL`, `NOT_ENOUGH_DATA` or `ERROR`. |
| Promotion rule | Only a lead can promote a version to production, and only when its latest gate verdict is `PASS`. An admin override needs a reason and goes to the audit log. |
| Change detection | The same version, baseline and suite (with its dataset bytes) reuse the earlier result. `force` runs the gate again. |
| CI | The `llmops gate` CLI and a composite GitHub Action. Exit code 0 passes, 1 blocks, 2 is an error. |
| Execution | Runs execute in the API process (development) or in Celery workers on Valkey (platform). A nightly job runs the gates of production versions. A reaper closes runs whose worker stopped. |

## Role in LLMOps Studio

```mermaid
flowchart LR
  dev[Engineer or CI] -->|llmops gate / API key| core[studio-core]
  ui[studio-ui] -->|session cookie| core
  core -->|registry, gates, audit| db[(Postgres)]
  core -->|run tasks, run events| vk[(Valkey)]
  vk --> w[studio-worker xN]
  beat[studio-beat] -->|nightly gates, reaper| vk
  w -->|LLM calls with a key| gw[llmops-gateway]
  w --> db
```

studio-core holds the state and the rules. The workers execute the runs. All LLM calls go through [llmops-gateway](https://github.com/LLMOps-Studio/llmops-gateway); the gateway limits the in-flight requests of each provider, thus more workers do not overload one GPU.

## Quick start

The platform stack starts studio-core, the workers, Postgres, Valkey and the gateway:

```bash
cd ../llmops-platform
make up      # creates the keys and secrets, then starts the stack
make smoke   # signs in and runs a release gate on the mock model
```

The first admin is `admin`. The password is `STUDIO_ADMIN_PASSWORD` in `llmops-platform/secrets/studio.env`.

Development mode (runs execute in the API process, SQLite database):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"            # add ",labs" for the old DAG routes
export GATEWAY_URL=http://localhost:8080
export STUDIO_ADMIN_USERNAME=admin STUDIO_ADMIN_PASSWORD=change-me-now
uvicorn llmops_studio.app:app --reload --port 8000
```

`scripts/e2e_stack.sh` starts the gateway with the mock provider and studio-core, and makes a team, two agents and an API key. CI uses this script. `STUDIO_EXECUTOR=celery` also starts a worker.

## Sign-in and access

| Client | Credential | Notes |
|---|---|---|
| Browser (studio-ui) | Cookie `studio_session` (httpOnly, SameSite=Strict) | A request that changes data must send the value of the `studio_csrf` cookie in the `X-CSRF-Token` header. |
| CI, scripts | `Authorization: Bearer lst_xxxx.<secret>` | Make a key with `POST /api/v1/me/api-keys`. The server keeps only a hash. The key has the access of its user. |

Too many failed sign-ins from one address or for one user name cause a temporary block.

Roles apply to one team. A role includes the permissions of the roles below it.

| Role | Permissions |
|---|---|
| `viewer` | Read the team, agents, versions, gates and runs. |
| `engineer` | `viewer`, and: make agents and versions, move a version to `candidate`, start gates and runs. |
| `lead` | `engineer`, and: change agents and team members, promote to `production`, retire versions. |
| Platform admin | All teams. Users, teams, the audit log, gate overrides. |

Edit `src/llmops_studio/auth/roles.yaml` to change the permissions of a role.

## Agent registry

An agent belongs to a team and has a type: `extraction`, `rag` or `chat`. The type selects the default gate suite.

A version is the spec of an agent: model, prompt, tools and params. You cannot change a version. A different spec makes a new version. The same spec gives the same content hash, and the registry returns the version that exists. A reference looks like `support/refund-bot@v3`.

```mermaid
stateDiagram-v2
  [*] --> dev
  dev --> candidate: engineer
  candidate --> production: lead, last gate PASS
  candidate --> dev: engineer
  production --> retired: lead, or a new production version
  dev --> retired
  candidate --> retired
```

When a version goes to `production`, the earlier production version goes to `retired`. An admin can promote without a `PASS` (the field `reason` is necessary). The audit log records the action `version.gate_override`.

## Release gates

A suite is a YAML file in `suites/`. It names a dataset, a scorer and the checks:

```yaml
name: rag
dataset:
  path: suites/rag.jsonl
  expected_field: answer
  fields: [context, question]
scorer: {name: contains}
checks:
  match: {min_ci_lower: 0.70}       # lower bound of the confidence interval
  latency: {p95_max_s: 10}
  vs_baseline: {alpha: 0.05}        # significance test against production
```

| Suite | Agent type | Dataset |
|---|---|---|
| `extraction` | `extraction` | 40 items |
| `rag` | `rag` | 40 items |
| `chat` | `chat` | 40 items |

`scripts/build_suite_data.py` makes the datasets from a fixed seed.

The studio compiles a suite into a normal workflow and runs it. The gate node of the workflow gives the verdict:

| Verdict | Meaning |
|---|---|
| `PASS` | All checks pass. |
| `FAIL` | One or more checks fail, or the version is significantly worse than the baseline. |
| `NOT_ENOUGH_DATA` | The sample is too small for the checks to decide. |
| `ERROR` | The run stopped before the gate node. |

The suite hash includes the bytes of the dataset. Thus a change to the data runs the gate again. A nightly job runs the gate of each production version at `STUDIO_NIGHTLY_HOUR_UTC`.

## CLI: llmops gate

The CLI needs only `httpx`, `pyyaml` and `pydantic`.

```bash
export STUDIO_URL=http://localhost:8000 STUDIO_API_KEY=lst_...
llmops gate support/refund-bot --spec agent.yaml --suite chat
llmops gate support/refund-bot@v3 --format json --output report.json
```

| Option | Default | Function |
|---|---|---|
| `--spec` | | Register this spec first (`team/agent` target). |
| `--suite` | agent type | Suite name. |
| `--baseline` | `production` | `production`, a version number, or `none`. |
| `--force` | off | Do not reuse an earlier result. |
| `--format` | `markdown` | `markdown` or `json`. |
| `--output` | | Also write the report to this file. |
| `--timeout` | `1800` | Seconds to wait for the verdict. |

| Exit code | Meaning |
|---|---|
| `0` | `PASS` |
| `1` | `FAIL` or `NOT_ENOUGH_DATA` |
| `2` | Error, timeout or no access |

## GitHub Action

```yaml
- uses: LLMOps-Studio/llmops-studio@main
  with:
    target: support/refund-bot
    spec: agents/refund-bot.yaml
    studio-url: ${{ vars.STUDIO_URL }}
    api-key: ${{ secrets.STUDIO_API_KEY }}
```

| Input | Default | Function |
|---|---|---|
| `target` | | `team/agent` (with `spec`) or `team/agent@vN`. |
| `spec`, `suite`, `baseline`, `timeout` | | The same as the CLI options. |
| `fail-on-block` | `true` | Fail the step on `FAIL` or `NOT_ENOUGH_DATA`. |

Outputs: `verdict`, `exit-code` and `report`. The report also goes to the job summary. The CI of this repository runs the action against a stack with the mock provider, for a `PASS` case and a `FAIL` case.

## Run execution

`STUDIO_EXECUTOR` selects where runs execute.

| Value | Where | Use |
|---|---|---|
| `inline` | An asyncio task in the API process. At start, the API closes runs that a stopped process left open. | Development, tests. |
| `celery` | Celery workers, queue `runs`, broker Valkey. Run events go to the browser through Valkey pub/sub. | Platform. |

Commands of the platform services:

```bash
celery -A llmops_studio.worker.app worker -Q runs --concurrency 2
celery -A llmops_studio.worker.app beat
```

While a run executes, its worker writes a heartbeat every 30 seconds. Every 5 minutes, the reaper closes:

- running runs without a heartbeat for 3 minutes, and
- runs that did not start in 24 hours.

If a stopped worker sends its result after the reaper closed the run, the studio does not record the result.

## API

All paths start with `/api/v1`. `{agent}` is `/teams/{team}/agents/{agent}` and `{version}` is `{agent}/versions/{n}`.

| Method and path | Permission | Function |
|---|---|---|
| `POST /auth/login`, `POST /auth/logout` | | Sign in, sign out. |
| `GET /me` | signed in | The user, the teams and the permissions. |
| `GET, POST /me/api-keys`, `DELETE /me/api-keys/{prefix}` | signed in | API keys of the user. |
| `POST /users`, `GET /audit` | admin | Users, audit log. |
| `GET, POST /teams` | `team.read` / admin | Teams. |
| `PUT, DELETE /teams/{team}/members/{username}` | `team.members` | Team members and roles. |
| `GET, POST /teams/{team}/agents`, `GET {agent}` | `agent.read` / `agent.create` | Agents. |
| `GET, POST {agent}/versions`, `GET {version}` | `version.read` / `version.create` | Versions. |
| `POST {version}/stage` | by stage | Stage change. |
| `GET, POST {version}/gates`, `GET /gates/{id}` | `gate.read` / `gate.run` | Gate runs. |
| `GET /suites` | signed in | Suite names. |
| `POST /runs`, `GET /runs`, `GET /runs/{id}` | `run.create` / `run.read` | Workflow runs. |
| `GET /runs/{id}/events` | `run.read` | Server-sent events of a run. |
| `GET /nodes`, `POST /workflows/validate` | open / signed in | Node catalog, workflow check. |
| `GET /health` (no prefix) | | Liveness. |

## Configuration

| Variable | Default | Function |
|---|---|---|
| `STUDIO_DATABASE_URL` | `sqlite+aiosqlite:///./studio.db` | Database. The platform uses Postgres (`postgresql+asyncpg://...`). |
| `STUDIO_ADMIN_USERNAME`, `STUDIO_ADMIN_PASSWORD` | | At start, the studio makes this admin if no user exists. |
| `STUDIO_COOKIE_SECURE` | `false` | Set `true` behind HTTPS. |
| `STUDIO_EXECUTOR` | `inline` | `inline` or `celery`. |
| `VALKEY_URL` | `redis://localhost:6379/0` | Celery broker and run events. |
| `STUDIO_NIGHTLY_HOUR_UTC` | `2` | Hour of the nightly gates. |
| `STUDIO_SUITES_DIR`, `STUDIO_DATASETS_DIR` | `suites`, `datasets` | Suite files and datasets. |
| `GATEWAY_URL` | `OLLAMA_HOST`, else `http://localhost:8080` | URL of llmops-gateway. |
| `CORS_ALLOWED_ORIGINS` | `localhost:5173`, `localhost:3000` | Origins of the UI. |

### Database migrations

studio-core applies the Alembic migrations at start. In a checkout, use the `alembic` command. It reads `alembic.ini` and the database URL from `STUDIO_DATABASE_URL`.

```bash
alembic upgrade head
alembic revision --autogenerate --rev-id 0004 -m "add column x"
```

`tests/test_migrations.py` fails when the tables and the migrations differ.

## Old DAG engine

The first engine of the studio runs a graph of lab nodes from the canvas (`POST /api/v1/run-dag`, `/projects`, `/models`, `/dashboard`). These routes import all five labs: install the `labs` extra. Phase C moves the canvas to the new run API and removes these routes.

### Old engine architecture

```mermaid
graph TD
    UI["🖥️ React UI / React Flow Canvas<br/>:5173"] -->|JSON DAG payload| CORE["⚙️ Studio Core API<br/>FastAPI · :8000"]

    subgraph InProcess["In-process evaluation nodes"]
        CORE -->|"import & call directly"| RAG["📊 RAG Benchmark Lab<br/>chunking / retrieval grid search"]
        CORE -->|"import & call directly"| PROMPT["📝 PromptOps Lab<br/>prompt A/B regression"]
        CORE -->|"import & call directly"| SCHEMA["🧩 Schema Lab<br/>Pydantic extraction"]
        CORE --> SCORER["🤖 LLM-as-Judge Scorer<br/>faithfulness / relevance"]
    end

    subgraph OverHTTP["Agentic nodes (separate microservices)"]
        CORE -->|"POST /review"| REVIEW["🔍 Review Lab :8005"]
        CORE -->|"POST /chat"| MEMORY["🧠 Memory Lab :8006"]
    end

    RAG --> LLM[("🦙 Ollama<br/>local inference")]
    PROMPT --> LLM
    SCHEMA --> LLM
    REVIEW --> LLM
    MEMORY --> LLM
    MEMORY --> CHROMA[("🗂️ ChromaDB<br/>vector store")]

    RAG -.->|log metrics| MLFLOW[("📈 MLflow<br/>:5000")]
    PROMPT -.->|log metrics| MLFLOW
    SCORER -.->|log scores| MLFLOW
```

Studio Core exposes `/api/v1/run-dag`, which accepts a graph of `{id, type, config}` nodes and `{source, target}` edges, topologically sorts it, and executes each node with the accumulated state of every upstream node available as `inputs`.

### Node output contract

Every node's `execute()` may be consumed by a downstream evaluator (most commonly `FaithfulnessRelevanceScorerNode`), so any node whose output could feed a scorer **must** return two string fields:

- `context` — the grounding material the node worked from (retrieved chunks, reference document, input code snippet, ...)
- `response` — the generated/produced output to be scored

This is documented directly on `BaseNode.execute()` so new node authors don't miss it. Two upstream nodes (`RAGConfigBenchmarkNode`, `PromptComparisonNode`) originally omitted these fields, which meant the scorer silently evaluated empty strings and produced meaningless 0/1 scores — this class of bug is why the contract is now written down explicitly rather than left implicit.

### Execution sequence

```mermaid
sequenceDiagram
    participant UI as React Canvas
    participant Core as Studio Core API
    participant Engine as DAG Engine
    participant Node as Evaluation Node
    participant MLflow

    UI->>Core: POST /api/v1/run-dag {nodes, edges}
    Core->>Engine: build graph, topological sort
    loop for each node in order
        Engine->>Node: execute(inputs = accumulated upstream state)
        Node->>Node: run lab logic (in-process or HTTP call)
        Node-->>Engine: {context, response, ...metrics}
        Engine->>Engine: state[node_id] = output
    end
    Engine-->>Core: final state (all node outputs)
    Core-->>UI: 200 OK {results}
    Core-->>MLflow: (async, per-lab) log_metrics
```

### Node catalog

| Node type | Backing lab | Execution mode | Purpose |
|---|---|---|---|
| `prompt_comparison` | PromptOps Lab | in-process | A/B regression between prompt versions |
| `rag_benchmark` | RAG Benchmark Lab | in-process | Grid search over chunk size/overlap/model |
| `schema_validation` | Schema Lab | in-process | Strict Pydantic extraction from unstructured text |
| `llm_judge_scorer` | `llmops-common` | in-process | Faithfulness/relevance scoring of any upstream `context`/`response` pair |
| `code_review` | Review Lab | HTTP (`:8005/review`) | Multi-agent static analysis (security/style/performance) |
| `conversational_memory` | Memory Lab | HTTP (`:8006/chat`) | Context-retention testing against ChromaDB-backed memory |

## Tests

```bash
pip install -e ".[dev,labs]"
pytest -q
```

The tests use SQLite in memory or in `/dev/shm`, `fakeredis` for Valkey, and the mock provider of the gateway. They need no GPU, no Docker and no paid API.

## Known limitations

- An SSE client that connects late does not get the earlier events of a run. The first event is a snapshot of the run, thus the client has the current state.
- The canvas of studio-ui still uses the old DAG engine. The screens for the registry and the gates come in phase C.
- The old engine calls the review and memory labs over HTTP with no retry.

## License

MIT. See [LICENSE](LICENSE).
