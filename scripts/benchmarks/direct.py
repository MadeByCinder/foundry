"""Single standalone Codex turn. Shares only launcher and stdio transport."""
import json
from pathlib import Path
import sys
import time

from foundry.cli import _launcher
from foundry.runtimes.stdio import StdioClient


def direct(cwd, prompt, model, receipt=None):
    client = StdioClient(_launcher(), str(cwd))
    try:
        info = client.initialize()
        policy = dict(approvalPolicy='on-request', approvalsReviewer='user')
        thread = client.rpc('thread/start', dict(cwd=str(cwd), sandbox='workspace-write',
                                                 model=model, **policy))
        if (thread['model'] != model or thread['cwd'] != str(cwd)
                or thread['sandbox']['type'] != 'workspaceWrite'
                or thread['sandbox'].get('networkAccess', False)
                or any(thread[k] != v for k, v in policy.items())):
            raise ValueError('Unmatched model or permissions')
        identity = thread['thread']['id']
        if receipt is not None:
            with receipt.open('x') as stream:
                json.dump(dict(model=thread['model'], runtime=info['userAgent']), stream)
        sandbox = dict(type='workspaceWrite', writableRoots=[str(cwd)], networkAccess=False,
                       excludeSlashTmp=True, excludeTmpdirEnvVar=True)
        turn = client.rpc('turn/start', dict(threadId=identity, cwd=str(cwd), summary='none',
            input=[dict(type='text', text=prompt)], sandboxPolicy=sandbox, **policy))['turn']['id']
        deadline = time.monotonic() + 180
        usage = None
        while time.monotonic() < deadline:
            message = client.next_notification(timeout=deadline-time.monotonic())
            params = message.get('params', {})
            if params.get('threadId') != identity:
                continue
            if message['method'] == 'thread/tokenUsage/updated' and params.get('turnId') == turn:
                total = params['tokenUsage']['total']
                usage = {k: total[k] for k in ('inputTokens', 'cachedInputTokens', 'outputTokens',
                         'reasoningOutputTokens', 'totalTokens') if type(total.get(k)) is int}
            if message['method'] == 'turn/completed' and params['turn']['id'] == turn:
                return dict(status=params['turn']['status'], model=model, usage=usage,
                            runtime=info['userAgent'])
        raise TimeoutError
    finally:
        if not client.close():
            raise RuntimeError('Unconfirmed runtime shutdown')


if __name__ == '__main__':
    print(json.dumps(direct(Path(sys.argv[1]), Path(sys.argv[2]).read_text(), sys.argv[3],
                            Path(sys.argv[4]) if len(sys.argv) == 5 else None)))
