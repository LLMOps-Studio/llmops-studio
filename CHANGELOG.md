# Changelog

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
