"""Opt-in controlled client loss on disposable local source. Never replay work."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import time

from run import CASES, DIRECT, PY, SQLiteSessionStore, TaskController, git, prepare, save


def processes():
    rows = subprocess.check_output(['ps', '-axo', 'pid=,ppid=,pgid='], text=True)
    return {pid: (parent, group) for pid, parent, group in
            (map(int, line.split()) for line in rows.splitlines())}


def descendants(pid):
    table = processes()
    tracked = {pid}
    while True:
        more = {child for child, (parent, _) in table.items() if parent in tracked}
        if more <= tracked:
            return tracked
        tracked.update(more)


def crash(root, arm, model):
    state = root / 'state'
    if arm == 'foundry':
        files = state / 'workspaces/workspaces'
        pattern = '*/checkout/calc.py'
        cmd = [PY, '-m', 'foundry', '--root', state, 'submit', 'crash', root/'task.json']
    else:
        files = root / 'direct'
        git(root, 'clone', '-q', '--no-local', str(root/'seed'), str(files))
        pattern = 'calc.py'
        cmd = [PY, DIRECT, files, root/'prompt', model, root/'direct-runtime.json']
    save(root / (arm + '.started'), dict(model=model, arm=arm))
    start = time.monotonic()
    original = (root/'seed/calc.py').read_bytes()
    with subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as child:
        try:
            while child.poll() is None and time.monotonic() - start < 270:
                target = next(files.glob(pattern), None)
                if target and target.is_file():
                    content = target.read_bytes()
                    if content and content != original:
                        tracked = descendants(child.pid)
                        child.kill()
                        if child.wait(timeout=5) != -9:
                            raise RuntimeError('Missed crash trigger')
                        break
                time.sleep(.025)
            else:
                raise RuntimeError('No edited active client. Inspect before continuing')
        finally:
            if child.poll() is None:
                child.kill()
    elapsed = time.monotonic() - start
    time.sleep(5)
    remaining = [p for p, (_, group) in processes().items() if p in tracked or group in tracked]
    result = dict(arm=arm, seconds_to_edit=round(elapsed, 3), remaining_observed=len(remaining),
                  edit_preserved=target.read_bytes() == content, digest=hashlib.sha256(content).hexdigest(),
                  retries=0, status=None, needs_reconciliation=None)
    if arm == 'foundry':
        store = SQLiteSessionStore(state/'events.db')
        current = TaskController(store).get('crash')
        rows = store.read('foundry.runtime/crash/attempt-1')
        runtime = [json.loads(row.event.payload_json)['state'] for row in rows
                   if row.event.kind == 'runtime.state'][-1]
        result.update(model=runtime['model'], runtime=runtime['runtime_version'])
        result.update(status=current.status.value, needs_reconciliation=current.needs_reconciliation,
                      attempts=current.attempts, evidence_count=len(current.evidence))
    else:
        result.update(json.loads((root/'direct-runtime.json').read_text()))
    save(root / (arm + '.json'), result)
    print(result, flush=True)
    if remaining:
        raise RuntimeError('Observed surviving processes. Inspect before continuing')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--model', required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    if any((p/'.git').exists() for p in (root, *root.parents)):
        parser.error('Use a new directory outside git')
    processes()
    root.mkdir(parents=True, mode=0o700)
    base = prepare(root, 'crash', CASES['crash'], args.model)
    save(root/'plan.json', dict(base=base, model=args.model, order=['direct','foundry']))
    for arm in ('direct', 'foundry'):
        crash(root, arm, args.model)
