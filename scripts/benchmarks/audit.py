"""Recheck retained results against separate, more extensive local oracles."""
import argparse
import hashlib
import json
from pathlib import Path

from report import summarize
from run import grade
from foundry.workspaces import LocalWorkspaceProvider
from foundry.verification import ArtifactStore, LocalVerifier
from foundry.persistence import SQLiteSessionStore

EXTRA = {
    'simple': """from pages import pages
for size in (1, 7, 97, 2**63+1):
    for n in (0, 1, size-1, size, size+1, 2**101, 10**400+1):
        q, r = divmod(n, size)
        assert pages(n, size) == q + bool(r)
""",
    'multi': """from report import render
from ledger import totals
from decimal import Decimal
for n in range(-301, 302):
    rows = [('z', n), ('a', 3), ('a', -3)]
    assert totals(iter(rows)) == {'a':0, 'z':n}
    assert render(iter(rows)).splitlines() == ['a: 0.00', 'z: %.2f' % (Decimal(n)/100)]
""",
    'regression': """from labels import unique
from itertools import product
for seq in product(['I', 'i', 'İ', 'ß', 'ss', ' SS', 'SS', 'Σ', 'ς', ''], repeat=3):
    expected = [x for i,x in enumerate(seq) if all(x.casefold()!=y.casefold() for y in seq[:i])]
    assert unique(iter(seq)) == expected
""",
    'revision': """from price import discount
for n in (10**60, 10**60+1, 10**60+9, 2**63-1):
    assert discount(n) == n - (n+9)//10
""",
}


def audit(root):
    rows = []
    for pair in summarize(root)['pairs']:
        name = pair['case']
        directory = root / f"{pair['repeat']}-{name}"
        state = directory / 'state'
        provider = LocalWorkspaceProvider(state/'workspaces')
        verifier = LocalVerifier(SQLiteSessionStore(state/'events.db'), provider,
                                 ArtifactStore(state/'artifacts'))
        receipt = verifier.load_report(name+'/attempt-1', pair['foundry']['manifest'])
        if any(e.source_snapshot != pair['foundry']['snapshot'] for e in receipt.evidence):
            raise ValueError('Snapshot differs from receipt')
        workspace = provider.restore(pair['foundry']['snapshot'], 'benchmark-review')
        if provider.snapshot(workspace) != pair['foundry']['snapshot']:
            raise ValueError('Retained restore has changed')
        paths = {'direct': directory/'direct', 'foundry': Path(provider.reopen(workspace))}
        for arm, path in paths.items():
            files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in path.iterdir() if p.is_file() and not p.is_symlink()}
            if files != pair[arm]['files']:
                raise ValueError('Evaluated files changed')
            passed = grade(path, EXTRA[name]) if name in EXTRA else None
            rows.append(dict(case=name, repeat=pair['repeat'], arm=arm, extra_pass=passed))
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    print(json.dumps(audit(parser.parse_args().root), indent=2))
