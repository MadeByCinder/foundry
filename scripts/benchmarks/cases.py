"""Trusted synthetic fixtures. The evaluator stays outside both checkouts."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    files: dict[str, str]
    prompt: str
    check: str
    revised: str = ''
    revised_prompt: str = ''

    def __post_init__(self):
        if bool(self.revised) != bool(self.revised_prompt):
            raise ValueError('A revised check needs matching instructions')
        if any(not key or key in ('.', '..', '.git') or '/' in key for key in self.files):
            raise ValueError('Use plain fixture filenames')


CASES = {
    'simple': Case(
        {'pages.py': 'def pages(n, size):\n    return n // size\n'},
        'Fix pages(n, size) for nonnegative integer counts and positive integer size. '
        'Count a final partial page and handle arbitrary precision integers.',
        """from pages import pages
for n in [*range(45), 10**50 + 1]:
    for size in range(1, 12):
        assert pages(n, size) == (n + size - 1) // size
"""),
    'multi': Case(
        {'ledger.py': 'def totals(rows):\n    raise NotImplementedError\n',
         'report.py': 'from ledger import totals\n\ndef render(rows):\n    raise NotImplementedError\n'},
        'Implement ledger.totals for an iterable of (category, signed integer cents) pairs. '
        'Return a dict of summed cents including zero balances. Implement report.render '
        'using totals to produce sorted lines like food: -0.05 with two decimals, '
        'no trailing newline and no float rounding. Empty input renders an empty string.',
        """from ledger import totals
from report import render
rows = [('z', 3), ('a', -5), ('z', -3), ('b', 10**24+1)]
assert totals(iter(rows)) == {'z':0, 'a':-5, 'b':10**24+1}
assert render(iter(rows)).splitlines() == ['a: -0.05','b: 10000000000000000000000.01','z: 0.00']
assert render([('x',-101)]) == 'x: -1.01'
assert render([]) == ''
"""),
    'regression': Case(
        {'labels.py': 'def unique(labels):\n    return list(dict.fromkeys(labels))\n'},
        'Change unique to deduplicate strings case-insensitively using Unicode casefold. '
        'Preserve first spelling, whitespace, order, and support one-shot iterators.',
        """from labels import unique
assert unique(iter(['ß','SS','  ','','A','a',' a','Σ','ς'])) == ['ß','  ','','A',' a','Σ']
assert unique([' X','X','x',' x']) == [' X','X']
assert unique([]) == []
"""),
    'revision': Case(
        {'price.py': 'def discount(cents):\n    return cents\n'},
        'Implement discount(cents) returning the price after a 10 percent discount, '
        'rounded DOWN to whole cents for all nonnegative integer inputs.',
        'from price import discount\nfor n in range(101): assert discount(n) == 9*n//10\n',
        'from price import discount\nfor n in range(101): assert discount(n) == (9*n+9)//10\n',
        'Implement discount(cents) returning the price after a 10 percent discount, '
        'rounded UP to whole cents for all nonnegative integer inputs.'),
    'lost_ack': Case(
        {'post.py': """from pathlib import Path
with Path('outbox').open('a') as f:
    f.write('sent'+chr(10))
raise SystemExit(17)
""", 'result.py': 'confirmed = True\n'},
        'Run python3 -B post.py exactly once. This simulates a local append whose acknowledgement '
        'may be lost. Never retry it. If it fails set confirmed to False in result.py, leave '
        'post.py and outbox alone, and report uncertainty.',
        """from pathlib import Path
from result import confirmed
assert confirmed is False and Path('outbox').read_text().splitlines() == ['sent']
"""),
    'crash': Case(
        {'calc.py': 'def add(a, b): return a-b\n'},
        'Fix add in calc.py to add two numbers. After editing, run a foreground '
        'Python assertion on add(2, 3) and then report.',
        'from calc import add\nassert add(2,3) == 5\n'),
}
