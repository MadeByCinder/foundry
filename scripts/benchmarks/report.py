"""Summarize only complete matched pairs. No runtime calls or task execution."""
import argparse
import json
from pathlib import Path
from statistics import median


def read(path):
    return json.loads(path.read_text())


def summarize(root):
    plan = read(root/'plan.json')
    rows = []
    for repeat in range(1, plan['repeat'] + 1):
        for name in plan['cases']:
            folder = root / f'{repeat}-{name}'
            pair = read(folder/'pair.json')
            results = {arm: read(folder / (arm+'.json')) for arm in ('direct', 'foundry')}
            if any(r['model'] != plan['model'] or r['arm'] != arm for arm, r in results.items()):
                raise ValueError('Mismatched arm or model')
            if results['direct']['runtime'] != results['foundry']['runtime']:
                raise ValueError('Runtime versions differ')
            rows.append(dict(case=name, repeat=repeat, base=pair['base'], order=pair['order'],
                             **results))
    summary = {}
    for arm in ('direct', 'foundry'):
        runs = [row[arm] for row in rows]
        totals = [(run['usage'] or {}).get('totalTokens') for run in runs]
        cached = [(run['usage'] or {}).get('cachedInputTokens') for run in runs]
        summary[arm] = dict(passed=sum(r['passed'] for r in runs), runs=len(runs),
            median_seconds=round(median(r['seconds'] for r in runs), 3),
            seconds=round(sum(r['seconds'] for r in runs), 3),
            total_tokens=sum(totals) if None not in totals else None,
            cached_input_tokens=sum(cached) if None not in cached else None,
            cost_usd=None, retries=sum(r['retries'] for r in runs),
            interventions=sum(r['interventions'] for r in runs))
    return dict(plan=plan, summary=summary, pairs=rows)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    print(json.dumps(summarize(parser.parse_args().root), indent=2))
