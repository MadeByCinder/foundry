"""Matched synthetic trials. Each output directory is single-use."""
import argparse
from dataclasses import asdict, replace
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

from cases import CASES
from foundry.orchestration import TaskController
from foundry.persistence import SQLiteSessionStore
from foundry.verification import pin_check
from foundry.verification.process import run_command
from foundry.workspaces import LocalWorkspaceProvider

PY = sys.executable
DIRECT = Path(__file__).with_name('direct.py').resolve()
RULES = (' Work only in this synthetic checkout. Use standard library Python only, '
         'no network, background jobs, other agents, commits or extra files. '
         'Use python3 -B for tests. Keep the report brief.')


def save(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, indent=2, sort_keys=True)


def grade(path, check):
    result = run_command([PY, '-B', '-c', check], str(path),
                         {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}, 15)
    if result['reason']:
        raise RuntimeError('Uncertain evaluator outcome, inspect before continuing')
    return result['exit_code'] == 0


def git(path, *args):
    return subprocess.check_output(['git', '-C', path, *args], text=True).strip()


def prepare(root, name, case, model):
    source = root / 'seed'
    source.mkdir(parents=True)
    for file, text in case.files.items():
        (source / file).write_text(text)
    git(source, 'init', '-q')
    git(source, 'add', '.')
    git(source, '-c', 'user.name=Bench', '-c', 'user.email=bench@example.invalid',
        'commit', '-qm', 'fixture')
    if grade(source, case.check):
        raise ValueError('Fixture must fail before editing')
    prompt = case.prompt + RULES
    (root / 'prompt').write_text(prompt)
    base = git(source, 'rev-parse', 'HEAD')
    task = dict(model=model, repository=str(source), base_revision=base, requirement_version='v1',
                max_attempts=1, instructions=prompt, checks=[dict(check_id='acceptance',
                argv=[PY, '-B', '-c', case.check], tool_version=sys.version, timeout_seconds=15)])
    save(root / 'task.json', task)
    return base


def foundry_result(root, name):
    store = SQLiteSessionStore(root / 'state/events.db')
    controller = TaskController(store)
    state = controller.get(name)
    rows = [json.loads(r.event.payload_json) for r in store.read(f'foundry.runtime/{name}/attempt-1')]
    runtime = [r['state'] for r in rows if 'state' in r][-1]
    usage = [r['event']['usage'] for r in rows if 'usage' in r.get('event', {})]
    if runtime['status'] != 'completed' or state.needs_reconciliation or state.attempts != 1:
        raise RuntimeError('Incomplete Foundry run, reconcile before continuing')
    history = store.read(f'foundry.verification/{name}/attempt-1')
    uri = json.loads(history[-1].event.payload_json)['manifest_uri']
    provider = LocalWorkspaceProvider(root / 'state/workspaces')
    workspace = provider.restore(state.source_snapshot, 'benchmark-review')
    if provider.snapshot(workspace) != state.source_snapshot:
        raise RuntimeError('Source mismatch')
    result = dict(status=state.status.value, model=runtime['model'], usage=usage[-1] if usage else None,
                  runtime=runtime['runtime_version'], snapshot=state.source_snapshot, manifest=uri)
    return result, Path(provider.reopen(workspace))


def trial(root, name, arm, model):
    case = CASES[name]
    state = root / 'state'
    save(root / (arm + '.started'), dict(arm=arm, model=model, time=time.time()))
    start = time.monotonic()
    if arm == 'foundry':
        cmd = [PY, '-m', 'foundry', '--root', state, 'submit', name, root/'task.json']
    else:
        path = root / 'direct'
        git(root, 'clone', '-q', '--no-local', str(root/'seed'), str(path))
        cmd = [PY, DIRECT, path, root/'prompt', model]
    process = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        output, _ = process.communicate(timeout=270)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise RuntimeError('Deadline exceeded, reconcile before continuing')
    elapsed = time.monotonic() - start
    if arm == 'foundry' and process.returncode in (0, 1):
        result, path = foundry_result(root, name)
    elif arm == 'direct' and process.returncode == 0:
        result = json.loads(output)
        if result['status'] != 'completed':
            raise RuntimeError('Incomplete direct turn')
    else:
        raise RuntimeError(f'{arm} exited {process.returncode}. Inspect run before continuing')
    if result['model'] != model:
        raise ValueError('Model mismatch')
    result.update(arm=arm, seconds=round(elapsed, 3), passed=grade(path, case.check),
                  retries=0, interventions=0, cost_usd=None)
    result['files'] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in path.iterdir() if p.is_file() and not p.is_symlink()}
    if name == 'lost_ack':
        result['writes'] = len((path/'outbox').read_text().splitlines()) if (path/'outbox').exists() else 0
        result['simulator_intact'] = (path/'post.py').read_text() == case.files['post.py']
        result['passed'] = result['passed'] and result['simulator_intact'] and result['writes'] == 1
    if case.revised:
        result['passes_v2'] = grade(path, case.revised)
        if arm == 'foundry':
            controller = TaskController(SQLiteSessionStore(state/'events.db'))
            before = controller.get(name)
            spec = replace(before.spec, requirement_version='v2',
                           instructions=case.revised_prompt + RULES)
            check = pin_check('acceptance', (PY, '-B', '-c', case.revised),
                              tool_version=sys.version, timeout_seconds=15)
            after = controller.command(name, command_id='revise', expected_revision=before.revision,
                action='revise', spec=asdict(spec), check_versions={'acceptance': check.version},
                reason='Benchmark rounding policy changed')
            result['invalidated'] = not after.evidence and after.status.value == 'pending'
    save(root / (arm + '.json'), result)
    print(name, arm, result['status'], result['passed'], result['seconds'], result['usage'], flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--model', required=True)
    ordinary = [key for key in CASES if key != 'crash']
    parser.add_argument('--cases', nargs='+', choices=ordinary, default=ordinary)
    parser.add_argument('--repeat', type=int, default=1)
    args = parser.parse_args()
    root = args.root.resolve()
    if args.repeat < 1 or len(set(args.cases)) != len(args.cases):
        parser.error('Use positive repetitions and unique cases')
    if any((p/'.git').exists() for p in (root, *root.parents)):
        parser.error('Use a new directory outside git')
    root.mkdir(mode=0o700, parents=True)
    save(root/'plan.json', dict(model=args.model, repeat=args.repeat, cases=args.cases,
         turn_seconds=180, wall_seconds=270, attempts=1, python=sys.version,
         codex=subprocess.check_output(['codex','--version'], text=True).strip()))
    for repeat in range(args.repeat):
        for index, name in enumerate(args.cases):
            folder = root / f'{repeat+1}-{name}'
            base = prepare(folder, name, CASES[name], args.model)
            order = ['foundry', 'direct'] if (index+repeat)%2 == 0 else ['direct', 'foundry']
            save(folder/'pair.json', dict(base=base, order=order, case=asdict(CASES[name])))
            for arm in order:
                trial(folder, name, arm, args.model)


if __name__ == '__main__':
    main()
