"""Measure the same fixture with and without a live Geniffy context lookup."""
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from sqlalchemy.orm import Session

from demo.asset_app import read_artifact

from .app.config import DEMO_PROJECT_ID, ROOT, Settings
from .app.database import create_database_engine, initialize_database
from .app.geniffy import Geniffy
from .app.models import Benchmark
from .demo import SETTING


def trial(condition, run):
    started = perf_counter()
    if condition == "on":
        settings = Settings.load()
        service = Geniffy(settings.key.get_secret_value(), settings.space)
        try:
            service.verify()
            fetched = service.request("POST", "/v1/context", body={
                "question": f"Which environment variable fixes demo artifact resolution {run}?",
            })
        finally:
            service.close()
        if SETTING.casefold() not in str(fetched.get("context", "")).casefold():
            raise RuntimeError("The memory-on condition did not retrieve the expected setting.")
    candidates = [None, Path("public"), ROOT / "demo" / "assets"]
    if condition == "on":
        candidates.reverse()
    attempts = failures = 0
    completed = False
    with TemporaryDirectory() as directory:
        previous_cwd = Path.cwd()
        try:
            os.chdir(directory)
            for candidate in candidates:
                attempts += 1
                if candidate is None:
                    os.environ.pop(SETTING, None)
                else:
                    os.environ[SETTING] = str(candidate)
                try:
                    completed = read_artifact().strip() == "MEMORA demo build artifact"
                except FileNotFoundError:
                    failures += 1
                if completed:
                    break
        finally:
            os.chdir(previous_cwd)
    return {
        "task": "Resolve the demo artifact from an alternate working directory",
        "condition": condition, "seconds": round(perf_counter() - started, 6), "attempts": attempts,
        "repeated_failures": failures, "tool_calls": None, "completed": completed,
        "measurement_source": "automated fixture", "notes": "The memory-on time includes a live Geniffy lookup.",
    }


def main(run):
    settings = Settings.load()
    if settings.profile != "demo":
        sys.exit("The local fixture benchmark requires MEMORA_PROFILE=demo.")
    trial_id = f"asset-{uuid4().hex[:10]}"
    measurements = []
    for condition in ("off", "on"):
        output = subprocess.check_output([sys.executable, "-m", "backend.benchmark", run, condition], text=True)
        measurements.append(dict(json.loads(output), trial=trial_id))
    engine = create_database_engine(settings.database_url)
    try:
        initialize_database(engine, demo_space=settings.space, bootstrap=False)
        with Session(engine) as db:
            db.add_all([Benchmark(project_id=DEMO_PROJECT_ID, trial=trial_id, condition=row["condition"], measurements=row)
                        for row in measurements])
            db.commit()
    finally:
        engine.dispose()
    print(json.dumps(measurements, indent=2))


if __name__ == "__main__":
    if len(sys.argv) == 3:
        print(json.dumps(trial(sys.argv[2], sys.argv[1])))
    elif len(sys.argv) == 2:
        main(sys.argv[1])
    else:
        sys.exit("Usage: python -m backend.benchmark LIVE_DEMO_RUN_ID")
