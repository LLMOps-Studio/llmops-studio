<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/brand/evenbeam-logo-dark.svg">
  <img src="docs/brand/evenbeam-logo.svg" alt="Evenbeam" height="48">
</picture>

# Evenbeam

**Open-source platform to build, evaluate and safely ship LLM agents.**

_Formerly LLMOps Studio._

This repository is the control plane: projects, teams, an agent registry with immutable versions, and release gates that block a bad agent version before production.

> This README uses ASD-STE100 Simplified Technical English.

![Workflow Studio: a release gate as a graph, after a run](docs/workflow-studio.png "Workflow Studio")

| Fleet | Agent | Gate run |
| --- | --- | --- |
| [![Fleet: the agents of a project and their last gate](docs/screenshots/fleet.png)](docs/screenshots/fleet.png) | [![Agent: the release flow and the versions](docs/screenshots/agent.png)](docs/screenshots/agent.png) | [![Gate run: each check with its 95% interval](docs/screenshots/gate-run.png)](docs/screenshots/gate-run.png) |
| The agents of a project, their stage and their last gate. | The release flow of one agent and its immutable versions. | Each check with its 95% interval and the threshold. |

Try the UI with sample data in the [demo of evenbeam-ui](https://github.com/evenbeam/evenbeam-ui#demo-on-github-pages).

## Contents

- [Highlights](#highlights)
- [Role in Evenbeam](#role-in-evenbeam)
- [Quick start](#quick-start)
- [Sign-in and access](#sign-in-and-access)
- [Projects](#projects)
- [Team work](#team-work)
- [Golden sets from traces](#golden-sets-from-traces)
- [Agent registry](#agent-registry)
- [Release gates](#release-gates)
- [CLI: evenbeam gate](#cli-evenbeam-gate)
- [GitHub Action](#github-action)
- [Run execution](#run-execution)
- [Nightly check, run queue and quotas](#nightly-check-run-queue-and-quotas)
- [Upload checks](#upload-checks)
- [API](#api)
- [Configuration](#configuration)
- [Lab nodes](#lab-nodes)
- [Tests](#tests)
- [Known limitations](#known-limitations)
- [License](#license)

## Highlights

| Area | Function |
|---|---|
| Projects | Personal and team projects. A user sees only their personal projects and the projects of their teams. Agents, datasets, prompts, workflows and runs belong to one project. |
| Golden sets from traces | Upload a JSONL, Langfuse or OTel (OTLP JSON) trace file. Map the fields, review the candidate rows and accept them into a dataset as one new version. |
| Sign-in | argon2id passwords. Sign-up with a team invite link. Browser session in an httpOnly cookie with CSRF protection. API keys for CI and scripts. |
| Access | Team roles `viewer`, `engineer` and `lead` in `roles.yaml`. Platform admins. An audit log of all changes. |
| Agent registry | Each version is immutable and has a content hash of model, prompt, tools and params. Stages: `dev`, `candidate`, `production`, `retired`. |
| Release gates | A suite runs the agent version on a dataset and compares the result with the production version. The verdict is `PASS`, `FAIL`, `NOT_ENOUGH_DATA` or `ERROR`. |
| Promotion rule | Only a lead can promote a version to production, and only when its latest gate verdict is `PASS`. An admin override needs a reason and goes to the audit log. |
| Change detection | The same version, baseline, suite (with its dataset bytes) and resolved inputs reuse the earlier result. A gate records the provider, upstream model and Ollama digest of each model, the dataset and corpus sha256 and the saved prompt (`resolved`). After `ollama pull` changes a digest, the gate runs again. `force` runs the gate again. |
| CI | The `evenbeam gate` CLI and a composite GitHub Action. Exit code 0 passes, 1 blocks, 2 is an error. |
| Execution | Runs execute in the API process (development) or in Celery workers on Valkey (platform). A queue starts the runs within a limit for the stack and a limit for each project. A reaper closes runs whose worker stopped. |
| Nightly check | Each night the production versions are checked again. A gate runs only when an input changed (model digest, suite, dataset, corpus, prompt) or the last gate is old. The report tells why each gate ran. |
| Quotas | An admin can set a daily limit of model requests and tokens for each project. Over the limit, a new run, gate or lab call gets HTTP 429. |

## Role in Evenbeam

```mermaid
flowchart LR
  dev[Engineer or CI] -->|evenbeam gate / API key| core[studio-core]
  ui[studio-ui] -->|session cookie| core
  core -->|registry, gates, audit| db[(Postgres)]
  core -->|run tasks, run events| vk[(Valkey)]
  vk --> w[studio-worker xN]
  beat[studio-beat] -->|nightly gates, reaper| vk
  w -->|LLM calls with a key| gw[evenbeam-gateway]
  w --> db
```

studio-core holds the state and the rules. The workers execute the runs. All LLM calls go through [evenbeam-gateway](https://github.com/evenbeam/evenbeam-gateway); the gateway limits the in-flight requests of each provider, thus more workers do not overload one GPU.

## Quick start

The platform stack starts studio-core, the workers, Postgres, Valkey and the gateway:

```bash
cd ../evenbeam-platform
make up      # creates the keys and secrets, then starts the stack
make smoke   # signs in and runs a release gate on the mock model
```

The first admin is `admin`. The password is `STUDIO_ADMIN_PASSWORD` in `evenbeam-platform/secrets/studio.env`.

Development mode (runs execute in the API process, SQLite database):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
export GATEWAY_URL=http://localhost:8080
export STUDIO_ADMIN_USERNAME=admin STUDIO_ADMIN_PASSWORD=change-me-now
uvicorn evenbeam.app:app --reload --port 8000
```

`scripts/e2e_stack.sh` starts the gateway with the mock provider and studio-core, and makes a team, two agents and an API key. CI uses this script. `STUDIO_EXECUTOR=celery` also starts a worker.

## Sign-in and access

| Client | Credential | Notes |
|---|---|---|
| Browser (studio-ui) | Cookie `studio_session` (httpOnly, SameSite=Strict) | A request that changes data must send the value of the `studio_csrf` cookie in the `X-CSRF-Token` header. |
| CI, scripts | `Authorization: Bearer lst_xxxx.<secret>` | Make a key with `POST /api/v1/me/api-keys`. The server keeps only a hash. The key has the access of its user. A project key (`project`, `role`) works in that project only, with a role that is not higher than the role of its user. A project key is never an admin key. |

Too many failed sign-ins from one address or for one user name cause a temporary block.

**Accounts.** An admin can deactivate a user: the sessions end and the API keys stop for good. No admin sets or knows the password of a user. An admin makes a link (`POST /users/{username}/password-link`) that works one time, for 24 hours. The user sets the password with it. The old password works until then, and the user can cancel the link in the profile. The profile also shows who made a link and when it was used. A new user sets the first password in the same way. If no admin can sign in, run `python -m evenbeam.auth.reset <username>` in the studio-core container; it reads the password from the standard input.

**Sign-up with an invite link.** A team lead or an admin makes a link on the Teams page (`POST /api/v1/teams/{team}/invites`). The link has a team role, an optional project and project role, an expiry (1 to 30 days) and a limit of sign-ups (1 to 500). Share one link with the whole team. Each person opens `/join/<token>`, picks a username and a password and joins with the roles of the link. The server keeps only a hash of the token. A lead can revoke a link at any time. The audit log records `invite.create`, `invite.revoke` and `invite.accept`.

A team role gives access to the team. A project role gives access to one team project. A team lead is a lead in every project of the team. A role includes the permissions of the roles above it in the table.

| Project role | Permissions |
|---|---|
| `viewer` | Read the agents, versions, gates, runs, datasets, prompts and notes of the project. |
| `reviewer` | `viewer`, and: start and stop gates, write notes. A reviewer cannot change agents, versions or datasets. |
| `engineer` | `reviewer`, and: make agents, versions, datasets, prompts, workflows and team projects, move a version to `candidate`, start runs, use the labs. |
| `lead` | `engineer`, and: promote to `production`, retire versions, mark the official golden set, add and remove project members. |
| Platform admin | Users, teams, providers, the audit log, gate overrides. An admin sees a team project only as a member of the team. |

To change the permissions, edit `src/evenbeam/auth/roles.yaml`.

## Projects

A project holds agents, datasets, corpora, prompts, workflows and runs. There are two kinds:

| Kind | Owner | Who sees it |
|---|---|---|
| Personal | One user | That user only. The first sign-in makes one (`<username>-personal`). A user with no team works here. |
| Team | One team | The members of the team see its name. Only a member with a project role (or a team lead) can open it. A new team gets a team project with the slug of the team. The user who makes a team project is its lead. |

- A project of another team answers 404, also when you know its address.
- A team project in which you have no role shows `member: false`. Its contents answer 403.
- Project members: `GET /api/v1/projects/{slug}/members`, `PUT` and `DELETE /api/v1/projects/{slug}/members/{username}`. The user must be in the team first (409). A user who leaves the team loses all roles in the projects of the team at once.
- A request selects the project with `?project=<slug>`. A list without it shows all projects that you see. A write without it goes to your personal project. `?project=*` is all projects.
- The same name can be in two projects. A gate setting, a `prompt_ref` or a `corpus_ref` of another project gets 422 or 404. A run reads only the files of its own project.
- An archived project keeps its data and refuses writes (409). There is no delete.
- The last lead of a team cannot leave the team or lose the lead role (409). Add a new lead first.

## Team work

| Feature | API | Who |
|---|---|---|
| Activity of a project | `GET /api/v1/projects/{slug}/activity?user=&kind=&before=&limit=` | Members of the project. The entries are from the audit log, newest first. `kind` is the first part of the action, for example `gate` or `version`. |
| Official golden set | `PUT /api/v1/assets/{id}/official` (`version`, `reason`; `null` clears it) | Project lead (`dataset.mark_official`). Datasets only. |
| Notes | `GET` and `POST /api/v1/notes?project=` on an agent, a version, a gate run or a dataset version | All members read. `reviewer` and up write. A note does not change. There are no threads and no notifications. |
| Provider access | `GET /api/v1/admin/provider-access`, `PUT /api/v1/admin/provider-access/{provider}` (`projects`; `null` opens it to all projects), `GET /api/v1/admin/provider-projects` (the names of all projects) | Platform admin. A run, a gate or a lab call of another project gets 403 and the audit entry `provider.denied`. `GET /api/v1/models?project=` shows only the models that the project can use. |
| Lab calls | `/api/v1/labs/{lab}/{path}?project=` (`rag`, `prompt`, `schema`, `memory`, `review`) | `GET`: members of the project. Other methods: `engineer` and up (`lab.use`). The studio checks the provider of each model and refuses a corpus or dataset sha256 of another project. Then it sends the call to the lab. The studio does not keep a run record. |

A gate setting can also set `margin`, the largest drop from the baseline that the gate accepts. The value must be lower than the margin of the suite.

## Golden sets from traces

Studio does not connect to live traffic. You export traces from your tool and upload the file.

| Format | What Studio reads |
|---|---|
| `jsonl` | One JSON object per line. Messages from `messages` or `input`, the answer from `output` or `answer`. Every key is in `source`. |
| `langfuse` | A Langfuse export (JSON list or JSONL) of traces or observations: `id`, `input`, `output`, `metadata`, `timestamp`. |
| `otel` | OTLP JSON (`resourceSpans`). Only GenAI spans: `gen_ai.input.messages` / `gen_ai.output.messages`, or the older `gen_ai.user.message` / `gen_ai.choice` events and `gen_ai.prompt.*` attributes. |

1. **Upload** (`POST /imports`). Limits: UTF-8, 10 MB, 20,000 records. Studio skips a record that it cannot read and gives its position.
2. **Map** (`PUT /imports/{id}/mapping`): dataset field ← path. Paths: `last_user`, `first_user`, `system`, `output`, `model`, `trace_id`, `metadata.<key>`, `source.<key>`. The mapping makes candidate rows. A trace is a candidate only one time in a project.
3. **Review** (`PATCH /candidates/{id}`): edit a row, or reject it.
4. **Accept** (`POST /imports/{id}/accept`): the rows go into a dataset as one new version. A row with an empty expected field cannot be accepted: a person writes the expected answer.

## Agent registry

An agent belongs to a project and has a type: `extraction`, `rag`, `chat` or `code`. The type selects the default gate suite.

A version is the spec of an agent: model, prompt, tools and params. You cannot change a version. A different spec makes a new version. The same spec gives the same content hash, and the registry returns the version that exists. A reference looks like `<project>/<agent>@vN`, for example `support/refund-bot@v3`.

```mermaid
stateDiagram-v2
  [*] --> dev
  dev --> candidate: engineer
  candidate --> production: lead, last gate PASS
  candidate --> dev: engineer
  production --> retired: lead, or a new production version
  retired --> production: lead, roll back with a note
  dev --> retired
  candidate --> retired
```

When a version goes to `production`, the earlier production version goes to `retired`. An admin can promote without a `PASS` (the field `reason` is necessary). The audit log records the action `version.gate_override`.

**Roll back.** A lead can put a retired version that was in production before back to production. The field `reason` is necessary; a new gate is not. A lead can set the team rule `rollback_needs_gate`: then the last gate of the version must be `PASS`.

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
  vs_baseline: {margin: 0.05, alpha: 0.05}  # at most 5 points worse than the baseline
```

| Suite | Agent type | Dataset |
|---|---|---|
| `extraction` | `extraction` | 40 items |
| `rag` | `rag` | 40 items |
| `chat` | `chat` | 40 items |
| `code` | `code` | 50 Python snippets: 34 with security issues on 36 known lines, 16 clean |

`scripts/build_suite_data.py` makes the datasets from a fixed seed. `scripts/make_code_suite.py` makes the `code` dataset.

**Code review suite.** A suite with `review: true` does not generate answers. The review lab reviews each snippet (field `code`) with the model of the version. The prompt of the version goes to the lab as the rules of the team (`instructions`). The expected output of an item is its security lines, e.g. `"4,9"`; empty means clean code. `findings_scorer` gives two rates. Only findings of medium or high severity count, and a finding counts for a line at most one line away:

- `security_recall`: the expected lines that a security finding names.
- `finding_precision`: the security findings that name an expected line.

A failed review names no line, so its lines count as missed. bandit, pylint and the AST check run in each review, so the rates measure the whole reviewer, not the model alone. The suite has no baseline comparison.

**Comparison with the baseline.** `vs_baseline` is a non-inferiority test on the same items. For each metric, the studio calculates the difference p_candidate − p_baseline and its one-sided lower bound at level 1 − alpha (Newcombe's paired score interval). The check passes when the lower bound is at least −margin. It fails when the observed difference is −margin or worse. When the observed difference is better than −margin but the interval is too wide, the result is `NOT_ENOUGH_DATA`, and `n_needed` gives the approximate number of items that is enough. Each metric must pass (intersection-union), so there is no multiplicity correction.

The studio compiles a suite into a normal workflow and runs it. The gate node of the workflow gives the verdict:

| Verdict | Meaning |
|---|---|
| `PASS` | All checks pass. |
| `FAIL` | One or more checks fail, or the version is significantly worse than the baseline. |
| `NOT_ENOUGH_DATA` | The sample is too small for the checks to decide. |
| `ERROR` | The run stopped with an error before the gate node. |
| `STOPPED` | A user stopped the gate. An earlier verdict of the version stays. |

The suite hash includes the bytes of the dataset. Thus a change to the data runs the gate again.

**Gate settings of an agent.** A lead can give an agent its own suite, an uploaded dataset version and stricter thresholds (`PUT {agent}/gate-settings`). A threshold can only go up, and a p95 limit only down; a looser value gets HTTP 422. An uploaded dataset must have the fields of the suite. The suite hash then includes the sha256 of the uploaded version and the changed thresholds, so a gate after a change does not reuse an earlier result.

**Datasets and prompts of a project.** Uploads are immutable: every change is a new version, stored once under its sha256 in `STUDIO_UPLOADS_DIR`. A JSONL dataset is UTF-8, at most 10 MB and 20,000 rows, one JSON object per line; a corpus is a PDF or a text file of at most 10 MB.

**Datasets and corpora by name.** A version can name its corpus (`corpus_ref: hr-handbook`), and the gate settings can name a dataset (`dataset: refund-golden`). The gate then reads the official version of that asset, else its latest version, and writes its sha256 in `resolved`. A sha256 in `corpus_ref` always reads that one version.

## CLI: evenbeam gate

The CLI needs only `httpx`, `pyyaml` and `pydantic`.

```bash
export STUDIO_URL=http://localhost:8000 STUDIO_API_KEY=lst_...
evenbeam gate support/refund-bot --spec agent.yaml --suite chat
evenbeam gate support/refund-bot@v3 --format json --output report.json
evenbeam gate refund-bot@v3 --project support
```

The target is `project/agent[@vN]`, as a gate report names a version, or, with `--project`, `agent[@vN]`. A team project has the slug of its team, so `team/agent` names the agent of the team's project.

| Option | Default | Function |
|---|---|---|
| `--project` | | The project of the agent. Then the target can be `agent[@vN]`. |
| `--spec` | | Register this spec first (target without `@vN`). |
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
- uses: evenbeam/evenbeam@main
  with:
    target: support/refund-bot
    spec: agents/refund-bot.yaml
    studio-url: ${{ vars.STUDIO_URL }}
    api-key: ${{ secrets.STUDIO_API_KEY }}
```

| Input | Default | Function |
|---|---|---|
| `target` | | `project/agent` (with `spec`) or `project/agent@vN`. |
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
celery -A evenbeam.worker.app worker -Q runs --concurrency 2
celery -A evenbeam.worker.app beat
```

While a run executes, its worker writes a heartbeat every 30 seconds. Every 5 minutes, the reaper closes:

- running runs without a heartbeat for 3 minutes, and
- runs that did not start in 24 hours.

If a stopped worker sends its result after the reaper closed the run, the studio does not record the result.

## Nightly check, run queue and quotas

**Run queue.** A new run gets the status `queued`. The queue starts it when the stack has fewer than `STUDIO_MAX_RUNNING` running runs and its project has fewer than `STUDIO_MAX_RUNNING_PER_PROJECT`. A value of 0 means no limit. When more projects wait, the queue starts first the run of the project with the fewest running runs, then the oldest run. Thus one project with many runs does not stop the other projects. The queue starts runs when a run ends, at start of the API and with the reaper. `GET /runs/queue` gives the waiting runs with their place.

**Nightly check.** At `STUDIO_NIGHTLY_HOUR_UTC` the studio checks each production version. A platform admin can change the hour or switch the check off in the app (Operate, System, Checks). It resolves the inputs of the gate again and compares them with the `resolved` of the last gate:

| Result | When |
|---|---|
| `ran` | An input changed: model provider, upstream model or Ollama digest, suite, dataset sha256, corpus sha256 or saved prompt. Or the version has no gate yet, or its last gate is older than `STUDIO_NIGHTLY_MAX_AGE_DAYS`. The new gate has `trigger: nightly` and `changes` (each input with its value before and after). |
| `skipped` | The inputs did not change. The last result stays. |
| `error` | The gate could not start, for example over the quota. |

`GET /revalidation/preview` lists the versions that the next check will run, with the changes. An admin can start a check at once with `POST /revalidation/nights`.

**Project quotas.** An admin sets the daily limits of a project with `PUT /admin/projects/{slug}/quota` (`requests_per_day`, `tokens_per_day`; `null` is no limit). A run adds its model calls and tokens when it ends; a lab call adds one request. When a limit is used, a new run, gate or lab call gets HTTP 429 (`quota_exceeded`), and the audit log gets `quota.exceeded`. The counts reset at 00:00 UTC.

## Upload checks

studio-core stores three kinds of uploads: datasets (JSONL), corpora (PDF or text) and trace files (JSON or JSONL). Before it stores a file, it does these light checks (`evenbeam.uploads`):

| Check | Rule |
|---|---|
| Size | At most 10 MB. The API stops to read the upload when it passes the limit. |
| Kind from the content | The first bytes give the kind, not the file name. Archives (ZIP, tar, gzip, bzip2, xz, 7z, RAR, zstd), programs (Linux, Windows, macOS, Java) and Python pickles are refused. A text file with NUL bytes is refused. |
| PDF active content | A PDF with `/JavaScript`, `/JS`, `/OpenAction`, `/AA`, `/Launch` or an embedded file is refused. The check also reads names that hide letters as `#xx` and the compressed streams of the PDF. |
| PDF compressed data | At most 10,000 streams, at most 64 MB of inflated data, and a stream that inflates past 10 MB must not grow more than 100 times. |

A refused upload gets HTTP 422 with the code `unsafe_file`, and the audit log gets `upload.rejected` with the user, the project, the file name, its sha256 and the reason. The file is not stored.

These checks do not open the file with a parser and do not scan for malware. A quarantine and a scanner without network access are planned after v1.0.0.

**Prompt injection.** A dataset row, a corpus page or a trace can contain text that tells the model to do something else ("ignore the rules above"). The upload checks do not find such text. The model reads it as data in a run, in a gate and in a lab call. Use only corpora and golden sets from sources that you trust, and read the rows of a new dataset version before a gate uses it.

## API

All paths start with `/api/v1`. `{agent}` is `/agents/{agent}?project=<project>` and `{version}` is `{agent}/versions/{n}`. The old address `/teams/{team}/agents/{agent}` also works: it goes to the team's project.

| Method and path | Permission | Function |
|---|---|---|
| `POST /auth/login`, `POST /auth/logout` | | Sign in, sign out. |
| `GET /me` | signed in | The user, the teams and the permissions. |
| `GET, POST /me/api-keys`, `DELETE /me/api-keys/{prefix}` | signed in | API keys of the user. |
| `GET, POST /users`, `GET /audit` | admin | Users, audit log. The log has the filters `action`, `actor`, `since` and `until`. |
| `PATCH /users/{username}`, `POST /users/{username}/password-link`, `POST /users/{username}/sign-out` | admin | Deactivate or activate a user; make a password link for a user; end the sessions of a user. |
| `GET, POST /password-links/{token}` | the link | Read a password link; set the own password with it. |
| `GET /me/password-links`, `POST /me/password-links/cancel` | signed in | The links that an admin made for you; stop the open one. |
| `PATCH /me` | signed in | Change your display name. |
| `PUT /me/password` | signed in | Change your own password. The other sessions end. |
| `GET, POST /teams/{team}/invites`, `DELETE /teams/{team}/invites/{prefix}` | `team.members` | Invite links of a team. The token is in the `POST` answer only. |
| `GET /invites/{token}`, `POST /invites/{token}/accept` | | The team and the roles of a link; sign up and sign in. |
| `GET, POST /teams`, `PATCH /teams/{team}` | `team.read` / admin / lead | Teams. `POST` can name the first `lead`. `PATCH` sets `rollback_needs_gate`. |
| `PUT, DELETE /teams/{team}/members/{username}` | `team.members` | Team members and roles. |
| `GET, POST /projects`, `GET, PATCH /projects/{slug}` | signed in / `project.write` | Projects that you see, with counts of agents, datasets, corpora, prompts and workflows. `PATCH` renames or archives. |
| `GET, POST /agents`, `GET {agent}` | `agent.read` / `agent.create` | Agents. |
| `GET, POST {agent}/versions`, `GET {version}` | `version.read` / `version.create` | Versions. A spec can refer to a saved prompt version (`prompt_ref`), a corpus version (`corpus_ref`, sha256 or name), RAG settings (`rag`) and a judge model (`judge`). Empty fields do not change the content hash. A version shows its latest stage decision with the note and the admin override mark. |
| `POST {version}/stage` | by stage | Stage change. |
| `GET, POST {version}/gates`, `GET /gates`, `GET /gates/{id}` | `gate.read` / `gate.run` | Gate runs with their rates, latency and checks. `GET /gates` has the filters `trigger`, `verdict` (`running`: no verdict yet) and `agent`, `offset`, `limit`, and the header `X-Total-Count`. |
| `GET /gates/{id}` usage | `gate.read` | A gate run also gives `usage`: the tokens of each model of its run and their cost, and the latency with time to first token (TTFT) and tokens per second. |
| `GET /gates/compare?a=&b=` | `gate.read` | Two gate runs: the spec fields that differ and the results side by side. A warning when the suites differ. |
| `GET /fleet` | `agent.read` | Production and candidate versions with their latest gate. Filters: `agent_type`, `verdict` (`none`: no gate), `offset`, `limit` (at most 500). The header `X-Total-Count` gives the number of all matching versions. |
| `GET /runs/queue` | `run.read` | The waiting runs with their place in the queue. |
| `GET /revalidation/nights`, `GET /revalidation/nights/{id}`, `POST /revalidation/nights` | `gate.read` / admin | Nightly checks and their reports: for each production version, `ran`, `skipped` or `error`, the reason and the gate. `POST` starts a check at once. |
| `GET /revalidation/preview?project=` | `gate.read` | Production versions whose inputs differ now from their last gate. |
| `GET /projects/{slug}/quota`, `PUT /admin/projects/{slug}/quota` | `agent.read` / admin | The daily limits of a project and its use today. |
| `GET /suites`, `GET /suites/{name}` | signed in | Suite names, a parsed suite with its hash. |
| `GET /system/status`, `GET /models` | signed in | Gateway, executor, run queue and the labs of the deployment (`installed`, `healthy`, compose profile); models of the gateway, each with its provider and `local`. |
| `GET /admin/providers`, `PUT /admin/egress` | admin (`platform.admin`) | Providers of the gateway with the API key status (never the key) and the egress allowlist. A change of the allowlist goes to the gateway and to the audit log (`gateway.egress`). |
| `GET, PUT /admin/prices` | admin (`platform.admin`) | Price per 1M input and output tokens of each provider. No price: 0, and no cost is shown. Audit: `provider.prices`. |
| `GET /datasets`, `GET /datasets/sample?path=` | signed in | Dataset files with item count, sha256 and the suites that read them; the first rows of one file. |
| `GET, POST /assets`, `GET /assets/{id}` | signed in / `asset.write` | Datasets (JSONL) and corpora (PDF, TXT) of the project with their versions. `POST` is a multipart upload; it gives version 1. |
| `POST /assets/{id}/versions`, `POST /assets/{id}/rows` | `asset.write` | A new version from a file, or from edited rows. The same content gives the existing version (`created: false`). |
| `GET /assets/{id}/versions/{n}/rows` | signed in | The rows of one dataset version. |
| `GET /assets/{id}/versions/{n}/file` | signed in | The stored file of one version. |
| `POST /assets/{id}/rows:append` | `asset.write` | A new dataset version: the rows of the latest version, then the new rows (e.g. bad memory turns for the golden set). |
| `GET, POST /prompts`, `GET /prompts/{id}`, `POST /prompts/{id}/versions` | signed in / `asset.write` | The prompt store: saved prompts with immutable versions and the agent versions that use each. |
| `GET /prompts/{id}/diff?base=&head=` | signed in | Line diff of the system text and the template of two versions. |
| `GET /prompts/in-use` | `version.read` | The prompts in the specs of agent versions. |
| `GET, PUT {agent}/gate-settings` | `agent.read` / `agent.update` | The suite, dataset version and stricter thresholds of the agent's gates. The dataset must be in the agent's project. |
| `GET, POST {agent}/datasets` | `agent.read` / `agent.update` | Each dataset version that the agent's gates read (sha256, rows, gates, last verdict). `POST` copies the suite's dataset into a new dataset of the project, and the gates use it. |
| `GET, POST /imports`, `GET /imports/{id}` | `asset.read` / `asset.write` | Trace imports. `POST` is a multipart upload (`format`, `file`). |
| `PUT /imports/{id}/mapping`, `GET /imports/{id}/candidates?status=` | `asset.write` / `asset.read` | Map the fields; list the candidate rows. |
| `PATCH /candidates/{id}`, `POST /imports/{id}/accept` | `asset.write` | Edit or reject a candidate; accept candidates into a dataset as one new version. |
| `GET /observability` | signed in | Latency p50/p95/p99, TTFT, tokens and rejections per key and model, from the gateway metrics. |
| `POST /runs`, `GET /runs?workflow_id=`, `GET /runs/{id}` | `run.create` / `run.read` | Workflow runs. A run with `workflow_version_id` belongs to that saved workflow version; the workflow must be the same as the version. A run with a node of a lab that the deployment does not run gets 422 before it starts. `GET /runs/{id}` gives `usage`: tokens per model (generate nodes and the RAG judge) and the cost. |
| `GET /runs/{id}/version-spec` | `run.read` | An agent version spec from the model, prompt and RAG nodes of a run. `missing` names the parts that the run does not have; `choices` lists the values of a grid. |
| `GET /runs/compare?a=&b=` | `run.read` | Two runs side by side: config differences of the nodes with the same id, rates with interval and n, latency p50/p95 with n, TTFT p50/p95 and tokens per second, gate verdicts and lab numbers. |
| `GET, POST /workflows`, `GET /workflows/{id}` | signed in / `run.create` | Saved Studio workflows with their versions. |
| `POST /workflows/{id}/versions`, `GET /workflows/{id}/versions/{n}` | `run.create` / signed in | A new version (the same workflow gives the existing one; node positions alone do not make a version); one version with its YAML and layout. |
| `POST /runs/{id}/pause`, `POST /runs/{id}/resume` | `run.stop` | Hold a queued or running run, and let the same run go on. The run keeps its answers and frees its place in the queue. Nodes that do not ask a model start again. A resume gives 409 when the dataset files changed. |
| `POST /runs/{id}/stop` | `run.stop` | Stop a queued, running or paused run. 409 when it has ended. |
| `POST /runs/{id}/continue` | `run.create` | Start a new run with the answers of a run that stopped or failed. |
| `GET /runs/{id}/events` | `run.read` | Server-sent events of a run. |
| `GET /nodes`, `POST /workflows/validate` | signed in | Node catalog, workflow check. |
| `GET /health`, `GET /metrics` (no prefix) | | Liveness, Prometheus metrics. |

Swagger UI is at `/docs`. Click **Authorize** and paste an API key: a bearer key needs no CSRF token.

`python -m evenbeam.demo` loads sample data through the API: team `support` with its team project, a lead (`lena`), a viewer (`vic`), `refund-bot` with a weak v1 and a good v2 prompt, and `ticket-triage`. It needs `STUDIO_ADMIN_USERNAME` and `STUDIO_ADMIN_PASSWORD`; `STUDIO_DEMO_PASSWORD` sets the password of the demo users. It can run again and does not add items twice. In the platform, `make demo` runs it.

`python -m evenbeam.openapi openapi.json` writes the OpenAPI document without a server. studio-ui generates its typed client from this file.

## Configuration

| Variable | Default | Function |
|---|---|---|
| `STUDIO_DATABASE_URL` | `sqlite+aiosqlite:///./studio.db` | Database. The platform uses Postgres (`postgresql+asyncpg://...`). |
| `STUDIO_ADMIN_USERNAME`, `STUDIO_ADMIN_PASSWORD` | | At start, the studio makes this admin if no user exists. |
| `STUDIO_COOKIE_SECURE` | `false` | Set `true` behind HTTPS. |
| `STUDIO_EXECUTOR` | `inline` | `inline` or `celery`. |
| `VALKEY_URL` | `redis://localhost:6379/0` | Celery broker and run events. |
| `STUDIO_NIGHTLY_HOUR_UTC` | `2` | Hour of the nightly check. |
| `STUDIO_NIGHTLY_MAX_AGE_DAYS` | `7` | The nightly check runs a gate older than this, also with no changed input. |
| `STUDIO_MAX_RUNNING` | `4` | Runs of the whole stack at one time (0: no limit). |
| `STUDIO_MAX_RUNNING_PER_PROJECT` | `2` | Runs of one project at one time (0: no limit). |
| `STUDIO_DEMO_FLEET`, `STUDIO_DEMO_FLEET_MODEL` | `0`, `mock` | The demo loads this number of fleet agents, each with a gate on this model. |
| `STUDIO_SUITES_DIR`, `STUDIO_DATASETS_DIR` | `suites`, `datasets` | Suite files and their datasets (in git). |
| `STUDIO_UPLOADS_DIR` | `uploads` | Uploaded datasets and corpora, one file per sha256. studio-core and the workers must share it. |
| `GATEWAY_URL` | `OLLAMA_HOST`, else `http://localhost:8080` | URL of evenbeam-gateway. |
| `REVIEW_LAB_URL`, `MEMORY_LAB_URL`, `SCHEMA_LAB_URL`, `PROMPT_LAB_URL`, `RAG_LAB_URL` | `http://<lab service>:8000` | URLs of the lab services for the lab nodes. A lab whose host name does not resolve is not installed: its compose profile does not run. |
| `GATEWAY_ADMIN_KEY_FILE` | | A file with `LLM_API_KEY=<admin key>`, for the Providers page. Only studio-core needs it. |
| `CORS_ALLOWED_ORIGINS` | none | Other origins that can call the API with the session of a user. The UI does not need it: it has the API on its own origin. |

### Database migrations

studio-core applies the Alembic migrations at start. In a checkout, use the `alembic` command. It reads `alembic.ini` and the database URL from `STUDIO_DATABASE_URL`.

```bash
alembic upgrade head
alembic revision --autogenerate --rev-id 0004 -m "add column x"
```

`tests/test_migrations.py` fails when the tables and the migrations differ.

## Lab nodes

A lab node sends one request to a lab service and gives the JSON answer on its `lab_result` output. The studio does not import the labs. Each lab runs as its own service. The node config is the request body, thus the canvas makes the form from the config schema.

The labs also run alone: the UI lab pages call them directly, without a workflow. A lab node is the same lab call as a step of a multi-step workflow.

| Node type | Lab | Request | Answer model |
|---|---|---|---|
| `code_review` | review-lab | `POST /review` | `ReviewReport`: summary and findings with `source` (bandit, pylint, ast, llm) |
| `schema_extract` | schema-lab | `POST /extract` | `Extraction` |
| `schema_probe` | schema-lab | `POST /probe/empty-input` | `ProbeReport`: refusal rate on texts with no data |
| `memory_chat` | memory-lab | `POST /chat` | `ChatTurn` |
| `memory_consistency` | memory-lab | `POST /consistency` | `ConsistencyReport` |
| `prompt_run` | promptops-lab | `POST /run` | `PromptRunReport`: outputs and determinism |
| `prompt_evaluate` | promptops-lab | `POST /evaluate` | `PromptEvaluation` |
| `rag_benchmark` | rag-benchmark-lab | `POST /benchmark` | `RagBenchmarkReport` |
| `retrieve` | rag-benchmark-lab | `POST /retrieve` | A dataset: each item gets the top-k chunks of a corpus in its `context` field |
| `code_review_set` | review-lab | `POST /review` per item | Predictions: the findings of each item as JSON (the `code` suite) |

The node fails when the lab does not answer, answers with an error status, or gives an answer without the fields of its answer model (`nodes/lab_results.py`). The error message names the lab and the request. Other fields of the answer stay in the result.

**RAG as separate steps.** `retrieve` → `generate` → `faithfulness` is a RAG pipeline on the canvas. `retrieve` needs `corpus_sha256` (an uploaded corpus version), `chunk_size`, `chunk_overlap` and `top_k`. A prompt template uses `{context}` and `{question}`. `faithfulness` asks a judge model that you pick (`judge_model`) if the context supports each answer, yes or no. It gives a rate with its Wilson interval. A failed judge call counts as not supported. The calls of the judge are on its `judgements` output, so the run counts their tokens apart from the model under test.

`rag_benchmark` takes the document as `raw_text` or as `corpus_sha256`, an uploaded corpus version. The node reads the corpus from `STUDIO_UPLOADS_DIR`. The text of a PDF comes from the lab's `POST /extract-document`.

## Tests

```bash
pip install -e ".[dev]"
pytest -q
```

The tests use SQLite in memory or in `/dev/shm`, `fakeredis` for Valkey, fake lab services, and the mock provider of the gateway. They need no GPU, no Docker and no paid API.

## Known limitations

- An SSE client that connects late does not get the earlier events of a run. The first event is a snapshot of the run, thus the client has the current state.
- A lab node calls its lab one time, with no retry.
- The upload checks are light: no parser, no malware scan, and no prompt injection check (see [Upload checks](#upload-checks)).
- The lab ports (8002 to 8006) stay open for development. A direct call to a lab does not go through the role and provider checks. Close these ports in production.

## License

Evenbeam is licensed under the Apache License 2.0. Versions released before 2026-12-21 were published under the MIT License. See [LICENSE](LICENSE) and [NOTICE](NOTICE).

## Trademarks

The Evenbeam name and logo are not licensed under Apache 2.0 and may not be used to endorse or name derived products without permission.
