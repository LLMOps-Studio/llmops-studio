# Changelog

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
