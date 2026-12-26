# Changelog

## 1.1.0

Version 1.0.1 has no release of its own: its changes are part of 1.1.0.

### Added
- **Try models** (`POST /projects/{slug}/try`): one question to one model, with the time and the tokens. The answer is not stored.
- Providers in the app: provider keys, provider models, the egress mode and the address of Ollama (`/admin/providers`, `/admin/ollama`). An admin enters a key; the gateway stores it encrypted and never shows it.
- Check **judge**: another model reads each answer and says good or bad. Its opinion counts in the gate. `/agents/{agent}/judge` compares the judge with a person first.
- Check **service**: your own program reads each answer. An admin allows the address. A request is signed, follows no redirect and never goes to an internal address. No answer gives ERROR, never PASS.
- Own gates (`/projects/{project}/suites`): start from a gate, change its limits, see the result on the last versions, propose it. A lead publishes it as a new version.
- Continue a stopped gate: it keeps the answers that it has.
- Messages: one webhook address for each team; a project can have its own address or only the inbox. The scheduler sends what waits for a person, and a summary each morning.
- Labs always on, on when needed, or off (`/admin/labs`).
- Workflow nodes `model_judge`, `service_check`, `schema_extract_set`, `schema_probe_set`, `memory_chat_set` and `memory_consistency_check`.
- Settings in the app: the hour of the nightly check, the age of a proof, and the runs at the same time (`/admin/operation`). A change needs no restart.
- Archive an agent, a dataset, a corpus, a prompt, a workflow or a team, and bring it back (`/archive`). Nothing is deleted. A live agent, a dataset of a gate and a team with open projects cannot go to the archive.
- Notes: change, delete, "needs an answer" and "solved".
- Continue a stopped run (`POST /runs/{run_id}/continue`).
- **Pause** a run or a gate (`POST /runs/{run_id}/pause`) and resume it (`/resume`). The run keeps its id and its answers and frees its place in the queue. Status `paused`, permission `run.stop`.
- `GET /fleet` names the newest version when its gate failed (`failed_newest`).
- `GET /admin/provider-projects`: the names of all projects, for the choice of who may use a provider.
- `GET /audit` has the filters `actor`, `since` and `until`.
- Edits: your display name (`PATCH /me`), the owner, contact and description of an agent (`PATCH /agents/{agent}`), the name of a team, the admin rights of a user, and descriptions (`PUT /descriptions`).
- The nightly check can be off (`nightly_on`). An admin can still start one.

### Changed
- A live version without a check in the last 26 hours is `not_checked` in the fleet, with the time of its last PASS. Before, it looked the same as a failed one.
- `STUDIO_MAX_RUNNING` and `STUDIO_MAX_RUNNING_PER_PROJECT` are first values. The settings in the app go before them.
- A delete keeps the row. Own gates, check services and trace files go to the archive and can come back; a deleted note is hidden.
- `CORS_ALLOWED_ORIGINS` is empty by default.
- Migration 0016.

### Security
- **No admin sets the password of a user.** `PUT /users/{username}/password` is gone. `POST /users/{username}/password-link` makes a link that works one time, for 24 hours. The old password works until the user uses the link. The user sees each link in the profile and can cancel it. `POST /users/{username}/sign-out` ends the sessions of a user.
- Encrypted in the database: display names, the reasons and details of the audit log, notes, errors, and the answers of runs and trace files. The key is a file outside the database. Rows of an earlier release are encrypted at the start. An earlier release cannot read them: make a backup before the update.
- A request over 12 MB is refused before it is read. An answer of the API never runs as a page.

### Fixed
- Labs that do not run no longer delay the calls to the gateway (`make up-lite`).


## 1.0.1 (part of 1.1.0)

### Added
- `POST /api/v1/runs/{run_id}/stop` stops a queued or running run (permission `run.stop`, engineer and reviewer roles and above). The run gets the status `stopped`. A gate gets the verdict `STOPPED`, which does not replace an earlier verdict.
- Roll back: a retired version that was in production before goes back to production with a note and without a new gate. `PATCH /teams/{team}` with `rollback_needs_gate` makes the gate necessary. Migration 0015.
- Accounts: deactivate or activate a user (`PATCH /users/{username}`), a new password from an admin (`PUT /users/{username}/password`), your own password (`PUT /me/password`), and `python -m evenbeam.auth.reset <username>` for an admin who cannot sign in.
- `POST /teams` takes `lead`, the first lead of the team.
- `GET /gates` has the filters `trigger`, `verdict` and `agent`. `GET /gates` and `GET /runs` have `offset` and the header `X-Total-Count`.
- `GET /models` gives `details`: the provider of each model, and whether it runs on this installation (`local`). A value that the gateway does not tell is `null`.

### Fixed
- Nightly check: an unexpected error of one version is an ERROR entry in the report, and the other versions continue.
- An admin outside a team gets the same 403 for an agent that exists and for one that does not.

## 1.0.0 (2026-12-22)

### Changed
- Renamed to Evenbeam: the repository is `evenbeam` (was `llmops-studio`), the package is `evenbeam` (was `llmops_studio`) and the command is `evenbeam` (was `llmops`), for example `evenbeam gate support/refund-bot@v3`. The GitHub Action is `evenbeam/evenbeam`. Brand files are in `docs/brand`.
- README: shorter, without old stage names.

### Added
- Upload checks (`evenbeam.uploads`): the kind of a file from its first bytes (archives, programs and pickles are refused), NUL bytes in text, PDF active content (`/JavaScript`, `/JS`, `/OpenAction`, `/AA`, `/Launch`, embedded files) and limits on the compressed streams of a PDF. A refused upload gets HTTP 422 `unsafe_file` and the audit entry `upload.rejected`.
- README: the upload checks and a note about prompt injection.
- Sign-up with team invite links. A team lead or an admin makes a link with a team role, an optional project role, an expiry (1 to 30 days) and a limit of sign-ups (1 to 500). Each person picks a username and a password at `/join/<token>` and joins with the roles of the link. Only the hash of the token is stored. Audit entries `invite.create`, `invite.revoke`, `invite.accept`. Migration 0014.

### Fixed
- A trace import stops to read the upload when it passes 10 MB. Before, it read the whole file first.

## 0.4.0 (Stage 4: fleet, run queue and project quotas)

### Added
- Run queue: a new run is `queued`. The queue starts runs within `STUDIO_MAX_RUNNING` and `STUDIO_MAX_RUNNING_PER_PROJECT`, first for the project with the fewest running runs. `GET /api/v1/runs/queue`.
- Nightly check: a gate runs only for a production version whose inputs changed or whose last gate is older than `STUDIO_NIGHTLY_MAX_AGE_DAYS`. Reports at `/api/v1/revalidation/nights`; `GET /api/v1/revalidation/preview` lists the versions that the next check runs.
- A gate run has `trigger` (`manual`, `ci`, `nightly`) and `changes` (the inputs that differ from the last gate).
- `corpus_ref` and the gate settings can name a corpus or dataset: the gate reads its official version, else its latest.
- Project quotas: daily model requests and tokens (`PUT /api/v1/admin/projects/{slug}/quota`, `GET /api/v1/projects/{slug}/quota`). Over the limit: HTTP 429 `quota_exceeded` and audit `quota.exceeded`.
- `/api/v1/fleet`: filters `agent_type` and `verdict`, pages (`offset`, `limit`) and the header `X-Total-Count`.
- Demo: `STUDIO_DEMO_FLEET=N` loads N agents with a gate each on `STUDIO_DEMO_FLEET_MODEL` (default `mock`).

### Changed
- Migration 0013: `runs.launched_at`, gate run `trigger` and `changes`, nightly reports, project quotas and daily use.
- Only the queue moves a run from `queued` to `running`.

### Fixed
- SQLite uses WAL and waits up to 30 seconds for a write lock, so parallel writes do not fail with "database is locked".

## 0.3.0 (Stage 3: teams, projects and project roles)

### Added
- Project roles: `viewer`, `reviewer`, `engineer`, `lead`. A team lead is a lead in every project of the team. A team member with no project role sees the project name only (`member: false`); its contents answer 403.
- Project members API: `GET`, `PUT`, `DELETE /api/v1/projects/{slug}/members/...`. `/me` shows `project_roles` and `project_permissions`.
- Project API keys: a key for one project, with a role that is not higher than the role of its user.
- Provider access per project (admin): `/api/v1/admin/provider-access`. A refused run, gate or lab call is in the audit log as `provider.denied`. `GET /api/v1/models?project=` shows only the allowed models.
- Activity of a project: `GET /api/v1/projects/{slug}/activity`. Audit entries now have a project.
- Official golden set: `PUT /api/v1/assets/{id}/official` (project lead).
- Notes on agents, versions, gate runs and dataset versions: `/api/v1/notes`.
- Lab calls through the studio: `/api/v1/labs/{lab}/{path}`, with the project role, provider and file checks.
- Gate settings: `margin`, only stricter than the suite.
- Demo data: the Knowledge team, four more projects and the Stage 3 personas.

### Changed
- Migration 0011: project members. Each team member gets their team role in every project of the team, so the access does not change on upgrade.
- Migration 0012: project API keys, `audit_log.project_id`, `assets.official_version_id`, notes, provider access.
- `roles.yaml`: the new role `reviewer` and the permissions `project.members`, `dataset.mark_official`, `note.write`, `lab.use`.
- A user who leaves a team loses their roles in the projects of the team.

## 0.2.0 (Stage 2: one person, more projects and agents)

### Added
- Personal and team projects. A user sees their personal projects and the projects of their teams; another project answers 404. The first sign-in makes the personal project. A new team gets a team project.
- `/api/v1/projects` (list with counts, create, rename, archive). An archived project refuses writes (409).
- `?project=` on the lists and the writes. The agent address is `/api/v1/agents/{agent}?project=`; the old `/api/v1/teams/{team}/agents/...` addresses still work.
- A gate setting, a prompt ref or a corpus ref of another project is refused. A run reads only the files of its own project.
- Agent datasets: `GET /agents/{agent}/datasets` (each dataset version that the gates read, with sha256, gates and the last verdict); `POST` makes a golden set from the suite's dataset and the gates use it.
- Trace import: JSONL, Langfuse export and OTel (OTLP JSON). Upload, map the fields, review the candidate rows, accept them into a dataset as one new version. A trace is a candidate only one time in a project.
- `llmops gate --project`; the target can be `agent@vN`.

### Changed
- Migration 0009: projects get a team or an owner; each team gets a team project with its agents; runs get a project. Migration 0010: trace imports and candidate rows.
- The last lead of a team cannot be removed (409).
- The platform admin sees a team project only as a member of the team.

## 0.1.0 (Stage 1: one person, one agent)

### Added
- Projects: every table has `project_id`; the install makes the project "personal".
- Versioned datasets and corpora (JSONL, PDF, TXT), stored by sha256. A row edit or an appended row makes a new version.
- Prompts and prompt versions in the studio database. Prompt diff.
- Gate settings of an agent: its own dataset version and stricter thresholds. A looser value is refused.
- Lab nodes for every lab call, with typed answers. RAG corpus by sha256.
- Saved workflows with versions; run history and run comparison.
- A version from a run; baseline choice; gate comparison; decision notes; export as YAML, JSON, Python and curl.
- Non-inferiority vs baseline with the paired Newcombe interval, a margin, and `n_needed`.
- Resolved inputs of a gate (provider, upstream model, Ollama digest, dataset, corpus, prompt, judge). A new digest runs the gate again.
- A judge model that you pick, with its own calls, time and tokens.
- Installed labs from DNS and health; a run with a lab that is not installed gets HTTP 422.
- Providers admin: key status, egress allowlist, token prices. Token usage and cost of runs and gates.
- Streamed gateway calls: time to first token and tokens per second in the latency profile.
- Nodes `retrieve` and `faithfulness`: RAG as separate steps.
- Gate profile `code`: the review lab on 50 Python snippets, security recall and finding precision.

### Changed
- `vs_baseline` takes `{margin, alpha}`. Holm correction is not part of the gate.
