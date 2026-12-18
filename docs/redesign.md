# MEMORA experience redesign

## Workflows

- **Architecture Guardian** records the decision, context, alternatives, trade-offs, consequences, and status.
- **RepoMentor** records ownership, entry points, runbook steps, and verification. Entries cite contributor-supplied references. It does not ingest Git or repository history.
- **ReviewDNA** records the trigger for a recurring finding, recommended change, severity, and verification.
- **IncidentMemory** records symptom, affected component, root cause or hypothesis, resolution, verification, prevention, and status.
- **Agent Handoffs** preserves the original author, records the receiving agent and completion time, and keeps the evidence and next steps in the same Geniffy source.

Workflow Studio stores these fields in labelled Geniffy sources. Its recall queries are scoped to the selected workflow. The Review Queue displays native Geniffy queue and draft counts separately from decided cross-session findings. An authorized owner makes approval or rejection decisions in Geniffy. Structured notes still report learning state separately.

## Safety and measurements

Recall rejects credential-shaped cues before making Geniffy requests. The transport independently rejects credential-shaped outbound inputs and sanitizes provider data before returning it to the frontend. Source deletion uses stable ownership metadata. A source whose text Geniffy redacts remains accessible as a metadata summary, and repeating deletion for an already-missing source succeeds.

Overview and Analytics use actual backend data. Live lookup timing covers recent dashboard requests and includes network latency. Benchmark cards group the measured pairs by their source. An automated fixture comparison is distinct from an independent agent experiment. SQLite stores timing and project metadata without storing cues or engineering content.

## Scope

The app still runs locally with one configured backend space. Repo registration does not authorize another space. Review-first remains owner-controlled. An automated fresh-process demonstration uses the existing restricted key in both processes, so it cannot establish two independent teammate credentials.

## Live verification

Four disposable records were submitted through the Architecture Guardian, RepoMentor, ReviewDNA, and IncidentMemory endpoints. Each returned the original structured fields on read-back, appeared in its workflow list, finished learning, and was cited by its labelled Geniffy context query. The architecture fixture also verified fact forgetting followed by source deletion and repeat deletion. The audit fixtures were removed. The fresh-process handoff run `3a95420f5e0b` recovered the original evidence and completed the handoff with a separate receiving-agent field.

The native Review queue and decided findings endpoints returned live responses. Geniffy reported Review-first off during this verification. An authorized owner enables Review-first and makes approval decisions.

The current fact-correction endpoint updated a separate disposable fact. An independent Geniffy search retrieved the corrected value before the fixture source and corrected fact were removed.

## Changed files

- Backend API and persistence: `backend/app/main.py`, `backend/app/memory.py`, `backend/app/geniffy.py`, `backend/app/config.py`, `backend/app/models.py`, and the new `backend/app/feature_workflows.py`.
- Backend verification and demo: `backend/tests/test_api.py` and `backend/demo.py`.
- Dashboard: `frontend/src/App.tsx`, `frontend/src/api.ts`, `frontend/src/components.tsx`, `frontend/src/pages.tsx`, `frontend/src/workflows.tsx`, `frontend/src/style.css`, and the new `frontend/src/studio.tsx`.
- Browser tooling: `frontend/vite.config.ts`, `frontend/playwright.config.ts`, and `frontend/tests/dashboard.spec.ts`.
- Documentation and safe defaults: `.env.example`, `README.md`, `docs/setup.md`, `docs/architecture.md`, `docs/final-audit.md`, and this report.
