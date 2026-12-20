# Live demo

For the separate Personal-account workspace demo, follow the [local hackathon runbook](hackathon-demo.md). It uses a new database and dedicated project spaces.

## Repeatable Geniffy workflow

The fixture in demo/ reads a build artifact relative to the process working directory unless MEMORA_DEMO_ASSET_DIR is an absolute path. Tests reproduce the error, verify that a frontend-origin change is irrelevant, and verify that the configured absolute path works.

1. Run `<venv-python> -m pytest demo -q`.
2. With the intended restricted key already configured, run `<venv-python> -m backend.demo` from the root. It writes a failed approach, verified fix, and handoff to Geniffy. It waits for learning, starts a separate reader, retrieves the original sources and learned context, reruns the tests, and completes the handoff. This adds three intentional demo records to the configured space.
3. Open the dashboard. Find the run ID in Memory Explorer, then open the completed record in Agent Handoffs.
4. Run `<venv-python> -m backend.mcp_probe` for a read-only native Geniffy MCP briefing check.
5. Run `<venv-python> -m backend.benchmark RUN_ID` to measure the fixture. This stores two actual measurements in local SQLite and does not write to Geniffy.

## Two coding agents with separate credentials

Each teammate connects to the same native Geniffy MCP endpoint using their own scoped key. Agent A calls briefing, runs the fixture tests, saves the observed failure and verified fix, and leaves a pending handoff with the specific remaining action. The project owner checks the native Review queue. Agent B opens a fresh session, calls briefing and search, finds the failed approach and evidence, reruns the verification test, and updates the handoff. Capture the actual agent interactions and dashboard after running them. The automated demo uses separate processes with a single credential.

## Recorded measurement

Trial **asset-e1d0f36b8d**, Geniffy demo **ef22788b5791**. Both conditions completed the same small fixture.

| Condition | Seconds | Attempts | Repeated failed approaches |
| --- | ---: | ---: | ---: |
| Memory off | 0.002368 | 3 | 2 |
| Memory on | 1.831457 | 1 | 0 |

The memory-on time includes scoped authentication and a live Geniffy context lookup. The deterministic fixture avoided two failed attempts and took longer overall. This is one measurement, so it does not support general timing or agent-token claims.

The live checks also verified the native MCP briefing and corrected a synthetic Geniffy fact. The shared space reported that Review-first was off at validation time. A project owner can turn it on in Geniffy before the separate-teammate demonstration.

## Six-slide outline

1. **MEMORA.** Collective engineering memory for coding agents.
2. **Problem.** A new agent session often repeats debugging and loses project decisions.
3. **Solution.** One Geniffy project space, with scoped native MCP access for each teammate.
4. **Architecture.** React dashboard, FastAPI adapter, and Geniffy memory. SQLite stores metadata and measurements.
5. **Demo.** Show the failed attempt, the verified fix, and a handoff recovered in a fresh session. [Insert capture from the two-agent run.]
6. **Impact and governance.** Show the recorded fixture comparison and Geniffy Review. Add independent agent trial results once measured.

## Two-minute talk track

**0:00–0:25.** Show the artifact failure and explain why a fresh agent might try the same dead end.

**0:25–0:55.** Show the failed approach and passing verification. Save the fix with evidence and leave a pending handoff.

**0:55–1:25.** Switch to Agent B. Retrieve the briefing and use the handoff to run the correct check.

**1:25–2:00.** Show the completed handoff in the dashboard, the native Review queue, and the honest memory-on/off measurements.
