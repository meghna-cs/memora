# MEMORA final audit

This report records the pre-redesign baseline. The [experience redesign notes](redesign.md) describe subsequent fixes and verification.

Audit date: 18 December 2026. Baseline: the MEMORA master specification, Studio1's rule book, and PS-05 Shared Memory for Coding Agents. Application source and configuration were inspected without reading or printing the contents of .env. The audit changed no application code and provisioned no credentials.

## Verdict

The Geniffy-backed MVP is demonstrable locally. The project needs additional evidence and owner action before it can meet the full Path 2 submission and live-final criteria. The two-process fixture is genuine persistence evidence with a single restricted credential. A two-agent run with separate credentials remains unverified.

## Priorities

| Priority | Finding | Required action |
| --- | --- | --- |
| P0 · Live final | The configured credential expires on **25 December UTC**. Studio1 lists the **26 December 2026** live final from **10:00 to 17:00 IST**. A key good through 25 December UTC expires around **05:30 IST** on the 26th. The current provisioning script also still requests the 25 December date. | Before the final, arrange separately scoped backend and teammate credentials valid through the entire judging window. Account for any earlier HTTP 201 provisioning attempt that never saved a credential. Have the authorized owner reconcile or revoke the unused key by its request ID before retrying. This audit created no key. |
| P0 · Review | The live Review endpoint returned **Review-first off**, with three queue entries. The dashboard reads and inspects the native queue. | Project owner turns on **Approve before agents use them** for team_nova and demonstrates a real review decision. |
| P0 · Two agents | Native MCP works and a fresh process retrieved saved knowledge. The two automated processes used one credential. | Capture two actual coding-agent sessions, preferably different tools, each with its own scoped key. Show a briefing and a prior failed approach before Agent B acts. |
| P0 · Submission evidence | The checkout has zero Git commits and no configured Git remote. An external submission or public copy could not be verified. The repo contains an outline and two-minute talk track. | Publish the reviewed public repository with meaningful commits. Add a screenshot or clip of the coding agent connected over MCP and link it from the README. Submit the working demo, repo, README, three-minute save/return/retrieve/continue video, and feedback form by the published deadline. |
| P1 · Structured source deletion | After forgetting the audit fact, Geniffy still listed its structured source, but the source-text response no longer began with the MEMORA record marker. The dashboard delete API returned HTTP 404 on the still-listed source. | Authorize source deletion from a stable server-controlled ownership marker, such as a project ID label looked up inside the configured space, and handle redacted or unreadable sources explicitly. Add a regression for the forget-then-delete sequence. |
| P1 · Credential-shaped input | An offline transport test proved a synthetic Geniffy-looking key in a context query is forwarded in the outgoing request body. The corresponding response was redacted. | Apply the same secret rejection or redaction used for memory submissions to all Geniffy-bound free-text queries. Keep secrets out of command-line arguments, logs, and recordings. |
| P1 · Benchmark claims | The fixture reliably exercises the flow but the harness already knows the correct path and reverses a prewritten candidate list after a keyword match. | Use it as a reproducible smoke comparison. For judging, measure an independent, blinded agent pair on the same task and record attempts and elapsed time separately. |
| P2 · Hardening | The app is deliberately loopback-only and has no end-user identity or role-based authorization. | Keep both services on loopback for the demo. Authenticate and authorize mutation routes before hosting a shared dashboard. |

[Studio1 rule book and submission dates](https://www.buildathon.studio1hq.com/rulebook) · [PS-05 track requirements](https://www.buildathon.studio1hq.com/problem-statements) · [Geniffy key expiry](https://docs.geniffy.com/api/keys)

## Feature coverage

| Feature | Status | Evidence and gaps |
| --- | --- | --- |
| **Agent Handoff OS** | Fully implemented for the local single-space MVP | The prior live run wrote a structured handoff, a fresh process read it and reran the fixture, and the same source was updated to completed. The audit browser rerun displayed the completed live handoff. The fields and update controls exist. Actual teammate-to-teammate continuation is tracked under AgentSync. |
| **Dead-End Firewall** | Implemented and live-tested as an advisory workflow | A live request through MEMORA retrieved seven labelled facts for the fixture error. Geniffy returned zero native attempt matches for this cue. A prior live demo persisted the failed approach and verified fix. The UI can show the warning and source context. A separate human-driven coding agent has yet to demonstrate skipping both dead ends before trying the fix. |
| **Architecture Guardian** | Partial | A disposable ARCHITECTURE record was written and read through the running FastAPI application against Geniffy. Architecture and decision records can be filtered and opened. Context, alternatives, trade-offs, consequences, and review status lack dedicated fields and workflow. Related-component recall uses generic Geniffy search and briefing. |
| **ReviewDNA** | Partial | CONVENTION and REVIEW_FEEDBACK use the same Geniffy record path, and the native Review queue returned real entries. Review-first was off. No fresh, category-specific write-to-recall run or approval was established. PR ingestion is outside the MVP and is absent. |
| **RepoMentor** | Partial | Live briefing and context retrieved the fixture knowledge in the prior fresh-process demo, and the audit reproduced a live context lookup. Records and handoffs can carry source references. Repository references are user-entered metadata. No repository connector, file validation, or Git history ingestion is implemented. |
| **IncidentMemory** | Partial | The INCIDENT category and form provide prompts for symptom, root cause, investigation, resolution, and prevention using the common Geniffy pipeline. The current record model stores these as free text. A distinct incident write, fresh incident recall, and incident-specific view were not independently demonstrated. |
| **AgentSync** | Partial | The backend binds requests to team_nova, requires a limited key, and rejects unrelated local project mappings. Native MCP initialization, briefing, and an implementation handoff succeeded in the earlier validation. No separate-key, different-client teammate run, active project-level synchronization view, or proof of continuous MCP use while building is available in this checkout. |

## Dashboard and data ownership

- **Overview** displays real Geniffy totals, handoffs, learned facts, verified fixes, and native sessions. It has no category distribution there. Analytics provides the category distribution. Sessions reflect Geniffy coding-session telemetry rather than dashboard clicks or every raw MCP tool call.
- **Projects** registers and edits name and repository metadata, selects a project, and shows credential configuration. A second space can be registered, but reads and writes are deliberately blocked with HTTP 409 until it has a compatible backend configuration. Project-specific recent activity is accessible from Overview, rather than shown in the project registry.
- **Memory Explorer** has real Geniffy data, category filtering, details, and native search. Source agent, date, confidence, and text filters apply to the current rendered page, not all records. Review queue state is not a filter for structured source notes. The local search placeholder mentions evidence even though its predicate checks title, summary, agent, and details.
- **Review Queue** reads native queue data and opens the owner workflow in Geniffy. Approve, reject, and edit are not local buttons. Geniffy documents that review decisions require a person or their authorized key. Structured notes go directly to Geniffy and may be learned before any approval. The Review-first switch governs session-derived skills, lessons, attempts, and rules.
- **Agent Handoffs** opens the live record and allows status and field edits. The full structured handoff workflow was observed in the fixture. **Analytics** provides per-category counts and a comparison table. It provides no approved-memory time series or advanced multi-agent metrics. The manual timing control has 0.01-second precision, so it cannot enter a fixture measurement under 0.01 seconds. The automated harness and stored comparison can represent that precision.
- **Settings** reports the actual connection and whether a key is configured, without returning it. Offline browser coverage exercised all seven pages, an empty state, loading, a provider error, a category filter and required form validation. The live browser test exercised Memory Explorer and the Handoffs details. It did not click every save, correction, or deletion control.
- **Storage boundary confirmed.** The running SQLite database contains only the project and benchmark tables. Engineering text, evidence, learned facts, and handoffs are read and written through Geniffy. There is no runtime mock datastore or offline memory fallback.
- **Credential boundary confirmed for the local demo.** The configured key stays server-side in the Authorization header. .env is ignored and the application source scan found no credential literal. Errors and provider responses are sanitized. The synthetic cue finding above concerns a key accidentally pasted by a user, not the backend exporting its configured credential.

[Dashboard code](../frontend/src/pages.tsx) · [Explorer and handoffs](../frontend/src/workflows.tsx) · [Routes and isolation](../backend/app/main.py) · [SQLite models](../backend/app/models.py) · [Geniffy Review permissions](https://docs.geniffy.com/recall/review)

## Tests and live mutation evidence

| Check | Result |
| --- | --- |
| Python backend and fixture suite | **8 passed**. Starlette emits a deprecation warning for its current httpx-backed TestClient. |
| Playwright | **2 passed**. One isolated test covered navigation, empty/loading/error states, filters and form validation. One used the real previously persisted Geniffy demo records. |
| Node proof syntax and frontend production build | **Passed**, including TypeScript. The earlier live fresh-process proof remained the baseline and was not rewritten or repeated. |
| Fresh installation | **Passed on Windows with Python 3.11.9 and Node 24.13.0**. A temporary copy without .env or local dependencies installed Python requirements and the npm lockfile, built Vite, started FastAPI, initialized the default project, and returned the expected missing-credential status. The documented Python 3.12+ and macOS/Linux instructions were not executed. npm warned about esbuild's postinstall policy, and the production build still passed. |
| Native learned-fact correction | **Passed live.** MEMORA's PATCH returned success and a later Geniffy search independently found the corrected disposable fact. |
| Native learned-fact forget | **Passed live through MEMORA.** The disposable original fact delete returned 204 and read-back showed it was gone or forgotten. The corrected test fact was removed during cleanup. |
| Structured source deletion after fact forget | **Failed through MEMORA.** The source still appeared upstream, but its text no longer held the marker the route required, so the route returned 404 before deletion. Direct Geniffy source deletion then succeeded for that audit source, and the direct read-back returned 404. Existing project records were left alone. |
| Credential handling and SQLite | The ignore and source scans passed. Inspection of the local database showed only project and benchmark tables. The isolated forwarded-cue test reproduced the P1 issue with a synthetic value. |

API correction and fact-forget were exercised on one audit record. The app's standalone source-delete success is covered offline. The combined real forget-then-source-delete path remains the highest-priority functional bug. [Geniffy Memories API](https://docs.geniffy.com/api/memories) · [Geniffy Sources API](https://docs.geniffy.com/api/sources)

## Missing or unverified acceptance items

- Separate per-teammate key use, a fresh coding agent continuing without re-explanation, and screenshot or clip evidence of a coding agent connected while building.
- Review-first enabled, an observed authorized approval, and complete public submission evidence. The local README describes Geniffy and the repo contains a presentation outline, but the final video and submission are outside this checkout.
- Verified category-specific end-to-end flows for ReviewDNA and IncidentMemory. A dedicated architectural decision workflow, real repository-history ingestion, and structured source-note correction are absent. The Geniffy-backed artifact and learned-fact workflows are available.
- Interactive memory graph, advanced AgentSync, GitHub integration and richer relationships are listed as extensions in the master specification. The MVP has related-record links. No public deployment, repository license, or teammate roster was verified in this checkout.

## Benchmark assessment

The audit reran each condition in a fresh subprocess without persisting another trial. Both completed the same artifact-location fixture. The result reproduced the attempt counts documented in the demo guide.

| Condition | Audit time | Attempts | Known failed approaches attempted |
| --- | ---: | ---: | ---: |
| Memory off | 0.003701 s | 3 | 2 |
| Memory on | 2.918502 s | 1 | 0 |

Memory-on includes initialization and a live Geniffy context lookup. This is a deterministic fixture result. The run ID influences the query, but scoring checks only for the setting name and does not verify that it came from the named run. There is one fixed order, no counterbalancing, and no actual agent or token telemetry. Report the two avoided attempts as the observed fixture result. The memory-on path took longer in both documented and audit measurements. To make a general agent-impact claim, run multiple comparable trials, keep agents blind to the other condition, confirm provenance, and report retrieval latency and task effort separately.

[Benchmark harness](../backend/benchmark.py) · [Original recorded trial](demo.md#recorded-measurement)

## Exact final demonstration steps

1. **Prepare the account first.** Have the project owner confirm all demo credentials are still restricted to team_nova and valid through judging. Configure them privately per machine. Resolve any earlier successfully created but unused key. Enable **Approve before agents use them** in Geniffy Review and confirm that MEMORA reports it on.
2. **Prepare the submission and install from it.** Commit reviewed code and the blank .env.example to the public repo, excluding .env, local SQLite, generated files, and credential-bearing screenshots. Add README links to the adapter, shared agent workflow, MCP connection evidence and live demo. Follow the setup guide from a clean checkout. Open Settings and confirm **Connected** for team_nova. Keep the project scoped to synthetic or consented information.
3. **Run Agent A.** In a coding tool using teammate A's restricted key, call native MCP briefing and search before changing anything. Reproduce the fixture from a different working directory. Capture two actual failed approaches and the successful configuration test. Save the failed approaches and verified fix with evidence. Save a pending structured handoff with done work, blockers, and one actionable next step. Let Geniffy learn the source and walk through approval of a real queued skill if one is produced.
4. **Run Agent B.** Start a genuinely fresh coding session, preferably in a different tool and under teammate B's own restricted key. Call briefing and search for the issue. Show the earlier failed approaches, source, and handoff without re-explaining them. Run the verified check, complete the pending task, and update the same handoff. Reopen the dashboard and show the stored result. Use the read-only MCP probe as a diagnostic, not as a stand-in for this run.
5. **Show the comparison and governance.** Show a comparable memory-off run or explicitly label the existing deterministic benchmark. The defensible fixture result is two avoided attempts. Show live review/correction with disposable data and avoid relying on the structured source delete path until the verified bug is fixed. Do not display credentials or full request headers.
6. **Submit and rehearse.** Record Studio1's three-minute save/return/retrieve/continue video and capture the connected coding agents. Submit the required materials and feedback form by 19 December. Keep the two-minute internal talk track for rehearsal. If shortlisted, rehearse the 26 December live demo with credentials that will still work and retain a backup video for the venue-internet contingency.

[Setup](setup.md) · [Agent MCP configuration](geniffy.md#connect-codex-to-native-mcp) · [Existing demo](demo.md) · [Official submission checklist](https://www.buildathon.studio1hq.com/rulebook)
