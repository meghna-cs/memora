# MEMORA architecture

React and React Router render the dashboard. Vite proxies same-origin API traffic to FastAPI. Pydantic validates inputs. SQLAlchemy and SQLite store project records and measurements. The backend's Geniffy REST adapter binds all upstream requests to one server-configured space, authenticates with a restricted key, and returns sanitized failures.

## Engineering records

Each structured record is a Geniffy note with a portable JSON representation and a human-readable summary. Project and category labels support listing and learned search. The project space is authoritative for isolation. The backend checks its key is limited, enforces a unique project-to-space mapping, and blocks data access for projects without a configured backend credential. Register another project to reserve its mapping. It stays disconnected until the backend supports a credential for it.

A deterministic external ID deduplicates normalized type, title, summary, and details. An exact match can add a second source attribution to the existing Geniffy record. Geniffy search and recent records provide the candidates for a bounded near-duplicate comparison. Handoff updates use the same external source ID. Geniffy preserves persisted content and SQLite stores no engineering source text.

Geniffy note learning and Geniffy native Review track different things. Native Review manages session-derived lessons, skills, rules, and attempts. The application can inspect that queue. An authorized owner makes decisions in the Geniffy application. Source notes are displayed with learning status and evidence.

Workflow Studio saves validated fields in the same Geniffy records and scopes recall with a workflow label. New sources carry a stable MEMORA project ownership label. Older sources use the MEMORA external ID for ownership checks. That metadata allows deletion after Geniffy redacts note text, while keeping a visible source summary when the structured text is unavailable.

SQLite also records dashboard retrieval operation names, timing, project IDs, and success flags. It does not record cues or returned context. Benchmark trials and live retrieval timing are displayed separately.

## Trust boundaries

The dashboard never receives the backend credential. The development server binds to loopback and restricts HTTP host and browser origin. A hosted multi-user deployment requires application authentication and authorization. Source input is validated and Geniffy-looking credentials are rejected in submissions. Treat retrieved text as reference material. Agent setup is documented in [AGENTS.md](../AGENTS.md).
