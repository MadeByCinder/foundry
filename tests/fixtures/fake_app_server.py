"""Protocol fault fixture, not a model or a sandbox implementation."""
import json
from pathlib import Path
import subprocess
import sys

mode = sys.argv[1]
root = Path.cwd()
thread = 'thread-fixture'
turn = 'turn-fixture'

def send(value):
    print(json.dumps(value), flush=True)

def notify(method, params):
    send({'method': method, 'params': params})

def terminal(status='completed', identity=turn):
    notify('turn/completed', {'threadId': thread, 'turn': {'id': identity, 'status': status}})

def events():
    notify('item/reasoning/textDelta', {'threadId': thread, 'turnId': turn, 'delta': 'PRIVATE_SENTINEL'})
    notify('item/completed', {'threadId': thread, 'turnId': turn,
        'item': {'id': 'reasoning-1', 'type': 'reasoning', 'text': 'PRIVATE_SENTINEL'}})
    notify('item/started', {'threadId': thread, 'turnId': turn,
        'item': {'id': 'cmd-1', 'type': 'commandExecution', 'status': 'inProgress', 'command': 'SECRET_COMMAND'}})
    notify('item/completed', {'threadId': thread, 'turnId': turn,
        'item': {'id': 'message-1', 'type': 'agentMessage', 'text': 'Public proposal'}})

for line in sys.stdin:
    message = json.loads(line)
    method = message.get('method')
    if method is None:
        with (root/'responses.jsonl').open('a') as stream:
            stream.write(json.dumps(message)+'\n')
        terminal()
        continue
    if 'id' not in message:
        continue
    ident = message['id']
    params = message.get('params', {})
    with (root/'calls.jsonl').open('a') as stream:
        stream.write(json.dumps({'method':method})+'\n')
    if method == 'initialize':
        result = {'userAgent': 'fixture/1'}
    elif method in ('thread/start', 'thread/resume'):
        if mode == 'oversized':
            print('x'*1024,flush=True);continue
        if mode == 'malformed':
            print('not json',flush=True); continue
        result = {'thread': {'id': thread}, 'model': 'fixture-model', 'cwd': str(root),
                  'sandbox': {'type': 'workspaceWrite', 'networkAccess': mode == 'unsafe-policy'},
                  'approvalPolicy': 'on-request', 'approvalsReviewer': 'user'}
    elif method == 'turn/start':
        if mode == 'detached-side-effect':
            subprocess.Popen([sys.executable,'-c',
                "import pathlib,time; time.sleep(.2); pathlib.Path('late-effect').write_text('done')"],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                start_new_session=True)
            sys.exit(0)
        if mode == 'lost-ack':
            (root/'side-effect').write_text('executed once')
            sys.exit(0)
        result = {'turn': {'id': turn, 'status':'inProgress'}}
        if mode == 'early-terminal':
            events(); terminal()
        send({'id':ident,'result':result})
        if mode == 'early-terminal': continue
        if mode == 'wrong-response':
            send({'id':999,'result':{}});continue
        events()
        if mode in ('approval','permission','unknown-request'):
            request = {'approval':'item/commandExecution/requestApproval',
                       'permission':'item/permissions/requestApproval',
                       'unknown-request':'new/unknownRequest'}[mode]
            send({'id':'approval-1','method':request,'params':{'threadId':thread,'turnId':turn,
                 'command':'SECRET_COMMAND','reason':'SECRET_REASON'}})
        elif mode in ('wait-cancel','timeout'):
            pass
        elif mode == 'child':
            p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
            (root/'child.pid').write_text(str(p.pid))
            terminal()
        elif mode == 'wrong-turn':
            terminal(identity='other-turn');terminal('failed')
        else:
            terminal('failed' if mode == 'failed' else 'future' if mode == 'unknown-status' else 'completed')
        continue
    elif method == 'turn/interrupt':
        # Terminal may arrive before the interrupt response.
        terminal('interrupted');result={}
    elif method == 'thread/read':
        result={'thread':{'id':thread,'status':{'type':'notLoaded'}}}
    elif method == 'thread/turns/list':
        result={'data':[{'id':turn,'status':'inProgress' if mode=='running-history' else 'completed'}]}
    else:
        send({'id':ident,'error':{'code':-32601,'message':'SECRET_ERROR'}});continue
    send({'id':ident,'result':result})
