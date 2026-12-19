"""Prepare a synthetic CLI task or audit its completed snapshot independently."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from foundry.workspaces import LocalWorkspaceProvider


SOURCE = """def merge_ranges(ranges):
    result = []
    for start, end in ranges:
        if result and start < result[-1][1]:
            result[-1] = (result[-1][0], end)
        else:
            result.append((start, end))
    return result
"""

CHECKS = {
    'union': """from intervals import merge_ranges
assert merge_ranges([(6, 8), (1, 5), (2, 3), (5, 6)]) == [(1, 8)]
assert merge_ranges([(-3, -1), (1, 2), (-1, 0)]) == [(-3, 0), (1, 2)]
""",
    'input': """from intervals import merge_ranges
items = [(5, 6), (1, 2), (1, 2)]
before = items.copy()
assert merge_ranges(items) == [(1, 2), (5, 6)]
assert items == before
assert merge_ranges(iter(items)) == [(1, 2), (5, 6)]
assert merge_ranges([]) == []
""",
}


def prepare(root):
    root.mkdir(parents=True, exist_ok=False)
    source = root / 'source'
    source.mkdir()
    (source / 'intervals.py').write_text(SOURCE)
    for args in (['init', '-q'], ['add', 'intervals.py'],
                 ['-c', 'user.name=Foundry', '-c', 'user.email=fixture@example.invalid',
                  'commit', '-qm', 'Seed interval bug']):
        subprocess.run(['git', *args], cwd=source, check=True)
    checks = []
    for name, code in CHECKS.items():
        argv = [sys.executable, '-B', '-c', code]
        result = subprocess.run(argv, cwd=source, capture_output=True)
        if result.returncode != 1 or b'AssertionError' not in result.stderr:
            raise RuntimeError(f'Expected a baseline assertion failure for {name}')
        checks.append(dict(check_id=name, argv=argv, tool_version=sys.version))
        print(name, 'failed on original as expected')
    task = dict(repository=str(source), base_revision='HEAD', requirement_version='ranges-v1',
                instructions='In this synthetic repository edit only intervals.py. Fix merge_ranges '
                'to return a sorted list of tuples merging overlapping or touching half-open '
                'integer intervals, preserving gaps and nested endpoints. Accept any iterable of '
                'valid pairs (start < end), including empty input. Do not mutate input. '
                'Use standard library only. No external services, agents, or background jobs. '
                'Do not create other files. Keep the report short.', checks=checks)
    (root / 'task.json').write_text(json.dumps(task, indent=2))


def cli(root, action):
    return json.loads(subprocess.check_output(
        [sys.executable, '-m', 'foundry', '--root', root / 'state', action, 'ranges']))


def audit(root):
    state = cli(root, 'status')
    evidence = cli(root, 'evidence')
    manifest = evidence['manifest']
    snapshot = state['source_snapshot']
    if (state['status'] != 'completed' or manifest['source_snapshot'] != snapshot
            or manifest['runtime']['origin'] != 'runtime'
            or set(manifest['checks']) != set(CHECKS)
            or manifest['results'] != [e['artifact_uri'] for e in state['evidence']]
            or any(r['outcome'] != 'passed' or r['post_snapshot'] != snapshot
                   or r['exit_code'] != 0 for r in evidence['results'])):
        raise RuntimeError('Controller and verified receipt disagree')
    source = root / 'source'
    if (source / 'intervals.py').read_text() != SOURCE or subprocess.check_output(
            ['git', 'status', '--porcelain', '--ignored'], cwd=source):
        raise RuntimeError('Original fixture changed')
    provider = LocalWorkspaceProvider(root / 'state' / 'workspaces')
    workspace = provider.restore(snapshot, 'independent-review')
    path = Path(provider.reopen(workspace))
    if provider.snapshot(workspace) != snapshot or {p.name for p in path.iterdir()} != {'.git', 'intervals.py'}:
        raise RuntimeError('Unexpected snapshot content')
    print((path / 'intervals.py').read_text(), flush=True)
    subprocess.run([sys.executable, '-I', '-B', '-c', ORACLE], cwd=path, check=True)
    if provider.snapshot(workspace) != snapshot:
        raise RuntimeError('Audit modified source')
    print(json.dumps(dict(snapshot=snapshot, manifest=evidence['manifest_uri'],
                          attempts=state['attempts'], runtime=manifest['runtime']), indent=2))


ORACLE = """
import itertools, runpy
merge = runpy.run_path('intervals.py')['merge_ranges']
pairs = list(itertools.combinations(range(-2, 4), 2))
count = 0
for size in range(4):
    for case in itertools.product(pairs, repeat=size):
        covered = {x for a, b in case for x in range(a, b)}
        expected = list(zip(sorted(x for x in covered if x-1 not in covered),
                            sorted(x+1 for x in covered if x+1 not in covered)))
        actual = merge(iter(case))
        if actual != expected:
            raise RuntimeError((case, actual, expected))
        count += 1
print(count, 'independent cases passed')
"""


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'audit'))
    parser.add_argument('root', type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error('Use Python without optimization')
    (prepare if args.action == 'prepare' else audit)(args.root.resolve())
