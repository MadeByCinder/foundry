"""Opt-in live smoke test. Uses the host Codex login and synthetic Git source.

Run with --live and an EMPTY absolute --root outside this repository. Raw protocol
messages, tool output, credentials, and reasoning are never printed or saved by
Foundry. Codex retains its own session history under its normal host configuration.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tomllib

from foundry.contracts import TaskSpec
from foundry.orchestration import TaskController
from foundry.orchestration.runner import TaskRunner
from foundry.persistence import SQLiteSessionStore
from foundry.runtimes import CodexRuntime, codex_command
from foundry.workspaces import LocalWorkspaceProvider


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--live', action='store_true', required=True)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    root = args.root
    if not root.is_absolute() or (root.exists() and any(root.iterdir())):
        parser.error('--root must be an empty absolute directory')
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    source = root/'source';source.mkdir()
    (source/'calc.py').write_text('def add(a, b):\n    return a - b\n')
    for command in (['git','init','-q',str(source)], ['git','-C',str(source),'add','.'],
                    ['git','-C',str(source),'-c','user.name=Foundry Probe',
                     '-c','user.email=probe@example.invalid','commit','-qm','fixture']):
        subprocess.run(command,check=True)
    config_path = Path.home()/'.codex/config.toml'
    config = tomllib.loads(config_path.read_text()) if config_path.exists() else {}
    command = codex_command(disabled_mcp_servers=tuple(config.get('mcp_servers', {})))
    workspaces = LocalWorkspaceProvider(root/'workspaces')
    workspace = workspaces.prepare(str(source),'HEAD','prepare-fixture')
    store = SQLiteSessionStore(root/'events.db')
    controller = TaskController(store)
    task = TaskSpec('probe','requirements-1',
        'Work only in this synthetic fixture. Fix calc.py so add(2, 3) returns 5. '
        'Run a Python assertion. Do not use external services or spawn agents. '
        'Do not modify other files. Keep the final report short.', ('addition',))
    controller.create(task, {'addition':'v1'}, command_id='create')
    runtime = CodexRuntime(store,workspaces,command=command,turn_timeout=180,
        on_event=lambda event: print(json.dumps(event),flush=True))
    state = TaskRunner(controller,runtime).run('probe',workspace,command_id='claim',worker_id='probe-host')
    receipt = runtime.get('probe/claim')
    # Check an independent restore of the exact proposed content. This smoke check
    # is deliberately not injected as controller evidence: no verifier exists yet.
    restored = workspaces.restore(state.source_snapshot,'restore-fixture')
    subprocess.run([sys.executable,'-B','-c',
                    'from calc import add; assert add(2, 3) == 5'],
                   cwd=workspaces.reopen(restored),check=True)
    inspection = runtime.inspect('probe/claim')
    retry = runtime.execute(task, workspace, 'probe/claim')
    assert retry.source_snapshot == state.source_snapshot
    summary = {'controller_status':state.status.value, 'snapshot':state.source_snapshot,
               'runtime_status':receipt['status'], 'shutdown_confirmed':receipt['shutdown_confirmed'],
               'model':receipt['model'], 'runtime_version':receipt['runtime_version'],
               'restored_assertion':'passed', 'inspection':inspection,
               'retry_returned_original_snapshot':True}
    (root/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    print(json.dumps(summary,indent=2))


if __name__ == '__main__':
    main()
