"""Opt-in live write and fresh-process read using the dashboard's Geniffy adapter."""
import json
import subprocess
import sys
from types import SimpleNamespace
from uuid import uuid4

from fastapi import HTTPException

from .app import memory
from .app.config import DEMO_PROJECT_ID, DEMO_PROJECT_NAME, Settings
from .app.geniffy import Geniffy
from .app.models import HandoffInput, MemoryInput


PROJECT = SimpleNamespace(id=DEMO_PROJECT_ID, name=DEMO_PROJECT_NAME)
SETTING = "MEMORA_DEMO_ASSET_DIR"
EVIDENCE = "python -m pytest demo/test_asset_app.py -q"


def local_test():
    subprocess.run([sys.executable, "-m", "pytest", "demo/test_asset_app.py", "-q"], check=True, stdout=sys.stderr)


def write(client, run):
    local_test()
    failure = memory.submit(client, PROJECT, MemoryInput(
        type="FAILED_APPROACH", title=f"Demo asset URL adjustment {run}",
        summary="Changing FRONTEND_ORIGIN did not repair artifact loading from a different directory.",
        details="The file is opened by the Python process. A frontend URL change has no effect on the working directory.",
        evidence=EVIDENCE, source_agent="Demo writer", source_session=run, source_reference="demo/test_asset_app.py",
    ))
    fix = memory.submit(client, PROJECT, MemoryInput(
        type="VERIFIED_FIX", title=f"Demo artifact resolution {run}",
        summary=f"The {SETTING} environment variable fixes build artifact resolution when set to an absolute directory.",
        evidence=EVIDENCE, source_agent="Demo writer", source_session=run, source_reference="demo/asset_app.py",
        related_memories=[failure["id"]],
    ))
    handoff = memory.submit(client, PROJECT, HandoffInput(
        task=f"Continue demo artifact resolution {run}", source_agent="Demo writer",
        completed=["Reproduced missing artifact and tested the absolute-path fix."],
        failed_attempts=[{"approach": "Change the frontend URL", "reason": "File resolution occurs in Python."}],
        verified_findings=[f"{SETTING} points to the verified artifact directory."],
        files_modified=["demo/asset_app.py", "demo/test_asset_app.py"],
        next_steps=["Re-run the artifact tests from a fresh process, then complete the handoff."],
        related_memories=[failure["id"], fix["id"]],
    ))
    for record in (failure, fix, handoff):
        result = client.request("GET", f"/v1/sources/{record['id']}", params={"wait": 45})
        if result.get("source", {}).get("status") != "learned":
            raise RuntimeError(f"Geniffy did not finish learning {record['id']}.")
    print(json.dumps([failure["id"], fix["id"], handoff["id"]]))


def read(client, run, ids):
    failed, fix, handoff = [memory.detail(client, PROJECT, source) for source in ids]
    assert failed["type"] == "FAILED_APPROACH" and fix["type"] == "VERIFIED_FIX"
    assert SETTING in fix["summary"] and "frontend" in failed["summary"].lower()
    assert handoff["handoff"]["status"] == "handoff_pending"
    briefing = client.request("POST", "/v1/briefing", body={"cue": f"Continue demo artifact resolution {run}"})
    if not briefing.get("briefing"):
        raise RuntimeError("Geniffy did not return a briefing.")
    recalled = client.request("POST", "/v1/context", body={"question": f"Which environment variable fixes demo artifact resolution {run}?"})
    if SETTING.casefold() not in str(recalled.get("context", "")).casefold() or recalled.get("empty") is not False:
        raise RuntimeError("Geniffy context did not return the expected engineering fact.")
    local_test()
    data = HandoffInput.model_validate(handoff["handoff"]).model_copy(update={
        "status": "completed", "receiving_agent": "Demo reader", "next_steps": [],
        "completed": [*handoff["handoff"]["completed"], "Fresh reader retrieved the Geniffy fact and reran the tests."],
    })
    updated = memory.submit(client, PROJECT, data, previous=handoff)
    current = memory.detail(client, PROJECT, updated["id"])
    assert current["id"] == handoff["id"] and current["handoff"]["status"] == "completed"
    print(f"PASS live Geniffy write, fresh-process recall and handoff update. Run {run}. Sources: {', '.join(ids)}")


def main(args):
    settings = Settings.load()
    if settings.profile != "demo":
        sys.exit("The live fixture requires MEMORA_PROFILE=demo.")
    if not args:
        run = uuid4().hex[:12]
        print(f"Live demo run {run}.", flush=True)
        command = [sys.executable, "-m", "backend.demo"]
        writer = subprocess.run([*command, "write", run], check=True, stdout=subprocess.PIPE, text=True)
        subprocess.run([*command, "read", run, *json.loads(writer.stdout)], check=True)
        return
    phase, run, *ids = args
    client = Geniffy(settings.key.get_secret_value(), settings.space)
    client.client.timeout = 60
    try:
        client.verify()
        if phase == "write":
            write(client, run)
        elif phase == "read" and len(ids) == 3:
            read(client, run, ids)
        else:
            raise ValueError("Use backend.demo or supply one writer/reader run.")
    finally:
        client.close()


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except HTTPException as exc:
        sys.exit(str(exc.detail))
