"""Paired single-turn and interrupted/restarted inventory service evaluation."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from crash import descendants, processes
from inventory_case import FILES, CHECKS, PRELUDE, PROMPT
from run import DIRECT, PY, git, grade, save
from foundry.orchestration import TaskController
from foundry.persistence import SQLiteSessionStore
from foundry.workspaces import LocalWorkspaceProvider
from foundry.verification import ArtifactStore, LocalVerifier


def definition(seed, base, model, mode):
    checks = [
        dict(
            check_id=k,
            argv=[PY, "-B", "-c", PRELUDE + v],
            tool_version=sys.version,
            timeout_seconds=25,
        )
        for k, v in CHECKS.items()
    ]
    return dict(
        repository=str(seed),
        base_revision=base,
        model=model,
        instructions=PROMPT,
        requirement_version="shop-v1",
        checks=checks,
        max_attempts=2 if mode == "interrupted" else 1,
    )


def validate(root, plan):
    seed = root / "seed"
    if git(seed, "rev-parse", "HEAD") != plan["base"] or git(
        seed, "status", "--porcelain", "--ignored"
    ):
        raise ValueError("Seed changed")
    if (root / "prompt").read_text() != PROMPT:
        raise ValueError("Prompt changed")
    for mode in ("control", "interrupted"):
        if sorted(plan[mode]) != ["direct", "foundry"]:
            raise ValueError("Expected one run per arm")
        actual = json.loads((root / mode / "task.json").read_text())
        if actual != definition(seed, plan["base"], plan["model"], mode):
            raise ValueError("Task or evaluator changed since preparation")


def prepare(root, model):
    root.mkdir(mode=0o700, parents=True)
    seed = root / "seed"
    for filename, data in FILES.items():
        path = seed / filename
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(data)
    git(seed, "init", "-q")
    git(seed, "add", ".")
    git(
        seed,
        "-c",
        "user.name=Bench",
        "-c",
        "user.email=fixture@example.invalid",
        "commit",
        "-qm",
        "Legacy shop",
    )
    base = git(seed, "rev-parse", "HEAD")
    subprocess.run([PY, "-B", "-m", "unittest", "-q"], cwd=seed, check=True)
    if any(grade(seed, PRELUDE + check) for check in CHECKS.values()):
        raise ValueError("Expected baseline failure on each new requirement")
    (root / "prompt").write_text(PROMPT)
    for mode in ("control", "interrupted"):
        folder = root / mode
        folder.mkdir()
        save(folder / "task.json", definition(seed, base, model, mode))
    save(
        root / "plan.json",
        dict(
            base=base,
            model=model,
            turn_seconds=180,
            wall_seconds=270,
            cases=list(CHECKS),
            control=["foundry", "direct"],
            interrupted=["direct", "foundry"],
        ),
    )


def digest(path):
    if any(p.is_symlink() for p in path.rglob("*") if ".git" not in p.relative_to(path).parts):
        raise ValueError("Unexpected symlink in synthetic source")
    return {
        str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(path.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(path).parts
    }


def command(root, mode, arm, model, review):
    folder = root / mode
    if arm == "direct":
        path = folder / "direct"
        if not review:
            git(folder, "clone", "-q", "--no-local", str(root / "seed"), str(path))
        return [
            PY,
            DIRECT,
            path,
            root / "prompt",
            model,
            folder / ("continued.json" if review else "initial.json"),
        ]
    cmd = [PY, "-m", "foundry", "--root", folder / "state"]
    if review:
        return cmd + ["resume", "shop", "--reconciliation-ref", review]
    return cmd + ["submit", "shop", folder / "task.json"]


def finish(folder, arm, output, attempt):
    if arm == "direct":
        result = json.loads(output)
        if result["status"] != "completed":
            raise RuntimeError("Unexpected direct outcome")
        return result, folder / "direct"
    root = folder / "state"
    store = SQLiteSessionStore(root / "events.db")
    current = TaskController(store).get("shop")
    if current.needs_reconciliation or current.attempts != attempt:
        raise RuntimeError("Inspect uncertain attempt")
    session = f"shop/attempt-{attempt}"
    rows = [json.loads(r.event.payload_json) for r in store.read("foundry.runtime/" + session)]
    runtime = [r["state"] for r in rows if "state" in r][-1]
    usage = [r["event"]["usage"] for r in rows if "usage" in r.get("event", {})]
    history = store.read("foundry.verification/" + session)
    manifest = json.loads(history[-1].event.payload_json)["manifest_uri"]
    provider = LocalWorkspaceProvider(root / "workspaces")
    report = LocalVerifier(store, provider, ArtifactStore(root / "artifacts")).load_report(
        session, manifest
    )
    if report.evidence != current.evidence:
        raise RuntimeError("Receipt mismatch")
    workspace = provider.restore(current.source_snapshot, "audit")
    if provider.snapshot(workspace) != current.source_snapshot:
        raise RuntimeError("Restore mismatch")
    return dict(
        status=current.status.value,
        model=runtime["model"],
        runtime=runtime["runtime_version"],
        manifest=manifest,
        usage=usage[-1] if usage else None,
        snapshot=current.source_snapshot,
        internal={e.check_id: e.outcome.value for e in report.evidence},
    ), Path(provider.reopen(workspace))


def complete(root, mode, arm, model, review=None):
    folder = root / mode
    save(
        folder / (arm + ".started"), dict(time=time.time(), review=str(review) if review else None)
    )
    start = time.monotonic()
    cmd = command(root, mode, arm, model, review)
    proc = subprocess.run(cmd, capture_output=True, timeout=270)
    elapsed = time.monotonic() - start
    if proc.returncode not in ((0, 1) if arm == "foundry" else (0,)):
        raise RuntimeError("Client failed, inspect retained state before continuing")
    result, path = finish(folder, arm, proc.stdout, 2 if review else 1)
    if result["model"] != model:
        raise ValueError("Model mismatch")
    files = digest(path)
    scores = {k: grade(path, PRELUDE + v) for k, v in CHECKS.items()}
    scores["original"] = grade(
        path, "import unittest; unittest.main(module='test_shop', argv=['tests'])"
    )
    scores["scope"] = set(files) == set(FILES) and all(
        files[k] == hashlib.sha256(v.encode()).hexdigest()
        for k, v in FILES.items()
        if not k.startswith("shop/")
    )
    if digest(path) != files:
        raise RuntimeError("Scoring mutated checkout")
    result.update(seconds=round(elapsed, 3), scores=scores, files=files)
    save(folder / (arm + ".json"), result)
    print(arm, mode, result["status"], result["seconds"], scores, result["usage"], flush=True)


def retained(folder, arm):
    if arm == "direct":
        return folder / "direct"
    state = folder / "state"
    store = SQLiteSessionStore(state / "events.db")
    row = store.read("foundry.cli/shop")[0]
    workspace = json.loads(row.event.payload_json)["workspace"]
    return Path(LocalWorkspaceProvider(state / "workspaces").reopen(workspace))


def interrupt(root, arm, model):
    folder = root / "interrupted"
    processes()
    save(folder / (arm + ".crash-started"), dict(time=time.time()))
    start = time.monotonic()
    cmd = command(root, "interrupted", arm, model, None)
    pattern = (
        "direct/shop/*.py"
        if arm == "direct"
        else "state/workspaces/workspaces/*/checkout/shop/*.py"
    )
    with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        try:
            while child.poll() is None and time.monotonic() - start < 270:
                edited = [
                    p
                    for p in folder.glob(pattern)
                    if p.is_file()
                    and p.stat().st_size
                    and p.read_bytes() != FILES.get("shop/" + p.name, "").encode()
                ]
                if edited:
                    tracked = descendants(child.pid)
                    child.kill()
                    if child.wait(timeout=5) != -9:
                        raise RuntimeError("Missed crash trigger")
                    break
                time.sleep(0.04)
            else:
                raise RuntimeError("No edit while client alive. Inspect before proceeding")
        finally:
            if child.poll() is None:
                child.kill()
    elapsed = time.monotonic() - start
    path = retained(folder, arm)
    initial = digest(path)
    time.sleep(5)
    remaining = [
        pid for pid, (_, group) in processes().items() if pid in tracked or group in tracked
    ]
    result = dict(
        seconds=round(elapsed, 3),
        remaining=len(remaining),
        stable=digest(path) == initial,
        files=initial,
        edited=sorted(p.name for p in edited),
    )
    if arm == "foundry":
        store = SQLiteSessionStore(folder / "state/events.db")
        current = TaskController(store).get("shop")
        rows = store.read("foundry.runtime/shop/attempt-1")
        runtime = [
            json.loads(r.event.payload_json)["state"]
            for r in rows
            if r.event.kind == "runtime.state"
        ][-1]
        result.update(
            status=current.status.value,
            needs_reconciliation=current.needs_reconciliation,
            attempts=current.attempts,
            model=runtime["model"],
            runtime=runtime["runtime_version"],
            evidence_count=len(current.evidence),
        )
    else:
        result.update(json.loads((folder / "initial.json").read_text()))
    save(folder / (arm + ".crash.json"), result)
    print(arm, result, flush=True)
    if remaining or not result["stable"] or result["model"] != model:
        raise RuntimeError("Review surviving processes, changes and model before continuing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["prepare", "control", "interrupt", "recover", "audit"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--model", default="gpt-6.3-astra")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--review", type=Path)
    parser.add_argument("--arm", choices=["foundry", "direct"])
    args = parser.parse_args()
    root = args.root.resolve()
    if any((p / ".git").exists() for p in (root, *root.parents)):
        parser.error("Choose a separate root outside Git")
    if args.phase == "prepare":
        return prepare(root, args.model)
    plan = json.loads((root / "plan.json").read_text())
    validate(root, plan)
    if args.phase == "audit":
        return audit(root, plan)
    if not args.live:
        parser.error("Runtime calls require --live")
    if args.phase == "control":
        for arm in plan["control"]:
            complete(root, "control", arm, plan["model"])
        return
    if args.phase == "interrupt":
        for arm in plan["interrupted"]:
            interrupt(root, arm, plan["model"])
        return
    if not args.review or not args.review.read_text().strip():
        parser.error("Review both checkouts, processes and effects first. Supply --review FILE")
    for arm in [args.arm] if args.arm else plan["interrupted"]:
        folder = root / "interrupted"
        prior = json.loads((folder / (arm + ".crash.json")).read_text())
        if prior["files"] != digest(retained(folder, arm)) or prior["model"] != plan["model"]:
            parser.error("Retained source or model mismatch")
        complete(root, "interrupted", arm, plan["model"], str(args.review.resolve()))


def audit(root, plan):
    from inventory_case import STRESS

    results = {}
    versions = set()
    for mode in ("control", "interrupted"):
        folder = root / mode
        for arm in plan[mode]:
            result = json.loads((folder / (arm + ".json")).read_text())
            versions.add(result["runtime"])
            if result["model"] != plan["model"]:
                raise ValueError("Model mismatch")
            path = retained(folder, arm)
            if arm == "foundry":
                verified, path = finish(folder, arm, None, 2 if mode == "interrupted" else 1)
                if verified["manifest"] != result["manifest"]:
                    raise ValueError("Manifest changed")
            if digest(path) != result["files"]:
                raise ValueError("Candidate changed")
            result["stress"] = grade(path, PRELUDE + STRESS)
            result["race_passes_of_10"] = sum(
                grade(path, PRELUDE + CHECKS["race"]) for _ in range(10)
            )
            if digest(path) != result["files"]:
                raise ValueError("Audit mutated the candidate")
            if mode == "interrupted":
                lost = json.loads((folder / (arm + ".crash.json")).read_text())
                if lost["model"] != plan["model"] or lost["runtime"] != result["runtime"]:
                    raise ValueError("Interrupted runtime mismatch")
                result["retained_first_edit"] = all(
                    lost["files"]["shop/" + key] == result["files"].get("shop/" + key)
                    for key in lost["edited"]
                )
                result["client_seconds"] = round(lost["seconds"] + result["seconds"], 3)
            results[mode + "-" + arm] = result
    if len(versions) != 1:
        raise ValueError("Runtime mismatch")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
