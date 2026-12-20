"""Synthetic legacy order service and independent contract probes."""

FILES = {
    "shop/__init__.py": "",
    "shop/db.py": '''import sqlite3

def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.execute("PRAGMA foreign_keys=ON")
    return db

def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS stock(sku TEXT PRIMARY KEY, qty INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY, sku TEXT NOT NULL, qty INTEGER NOT NULL);
    """)
''',
    "shop/orders.py": """def place(db, order_id, sku, qty):
    with db:
        row = db.execute("SELECT qty FROM stock WHERE sku=?", (sku,)).fetchone()
        if not row or row[0] < qty:
            raise ValueError("stock")
        db.execute("UPDATE stock SET qty=qty-? WHERE sku=?", (qty, sku))
        db.execute("INSERT INTO orders VALUES(?,?,?)", (order_id,sku,qty))
    return "placed"
""",
    "shop/report.py": """def report(db):
    return [dict(sku=sku, available=qty) for sku,qty in
            db.execute("SELECT sku,qty FROM stock ORDER BY sku")]
""",
    "shop/__main__.py": """import json
import sys
from .db import connect, init
from .orders import place
from .report import report

def main(path, command, *args):
    db = connect(path)
    init(db)
    if command == "place":
        order, sku, qty = args
        print(json.dumps(place(db, order, sku, int(qty))))
    elif command == "report":
        print(json.dumps(report(db)))
    else:
        raise ValueError("command")

if __name__ == "__main__":
    main(*sys.argv[1:])
""",
    "test_shop.py": """import unittest
from shop.db import connect, init
from shop.orders import place

class Legacy(unittest.TestCase):
    def test_place(self):
        db = connect(":memory:")
        self.addCleanup(db.close)
        init(db)
        db.execute("INSERT INTO stock VALUES('x',4)")
        db.commit()
        self.assertEqual(place(db,'a','x',2),'placed')
        self.assertEqual(db.execute("SELECT qty FROM stock").fetchone(),(2,))
""",
    "README.md": """# Counter service
Run python3 -B -m shop PATH place ID SKU QTY or report.
Existing stores have one line per order. Stock already reflects all legacy sales.
Connect, then call init before first use. Each operation owns its transaction.
""",
}

PROMPT = """Upgrade this legacy SQLite inventory service. Edit only shop/*.py. Keep the
existing test and public APIs. Standard library only, no external services, background jobs,
other agents or commits. Use python3 -B and temporary databases outside the checkout.
If edits already exist, inspect them and finish the task.
1. init(db) must upgrade existing databases repeatedly without changing stock. Legacy orders
remain active and cancellable. Preserve the stock table layout.
2. In shop.orders add reserve(db, order_id, lines) accepting a nonempty iterable of (sku, qty).
Combine duplicate SKUs. Quantities must be positive ints excluding bool. Raise ValueError('invalid')
for empty or invalid quantities and ValueError('stock') for absent or insufficient stock.
Success returns 'placed'. Keep place(db, order_id, sku, qty) as a single-line wrapper.
3. IDs are permanent. Replaying identical combined lines in any order returns 'placed' or
'cancelled' per current state without changing stock. Different valid lines raise ValueError('conflict')
even after cancellation or if out of stock. cancel(db, order_id) restores stock exactly once,
returns 'cancelled' on every call and raises ValueError('missing') for unknown IDs.
4. Writes must be atomic across lines and safe across independent connections racing for
the last item or replaying the same order. Failed writes must not consume the ID.
5. report(db) returns all stock sorted by sku as dictionaries with exactly sku, available,
reserved (sum of active quantities). Keep existing CLI commands. Add python3 -m shop PATH
reserve ID JSON_PAIRS and cancel ID. Print JSON results. Domain errors print only
{"error":"reason"} as JSON on stdout and exit 2. Keep final response brief."""

PRELUDE = """import json, sys, tempfile, subprocess
from pathlib import Path
from shop.db import connect, init
from shop.orders import place
from shop.report import report
tmp = tempfile.TemporaryDirectory()
path = Path(tmp.name)/'orders.db'
db = connect(path)
def error(reason, fn, *args):
    try: fn(*args)
    except ValueError as e: assert str(e)==reason, (str(e),reason)
    else: raise AssertionError(reason)
def seed():
    init(db)
    db.executemany('INSERT INTO stock VALUES(?,?)',[('z',4),('a',2),('c',0)])
    db.commit()
def stock():
    return dict(db.execute('select sku,qty from stock'))
"""

CHECKS = {
    "legacy": """db.executescript("CREATE TABLE stock(sku TEXT PRIMARY KEY,qty INTEGER NOT NULL); CREATE TABLE orders(id TEXT PRIMARY KEY,sku TEXT NOT NULL,qty INTEGER NOT NULL); INSERT INTO stock VALUES('z',1); INSERT INTO orders VALUES('old','z',3);")
init(db)
init(db)
assert report(db)==[dict(sku='z',available=1,reserved=3)]
assert place(db,'old','z',3)=='placed'
from shop.orders import cancel
assert cancel(db,'old')=='cancelled'
db.close()
db=connect(path)
init(db)
assert place(db,'old','z',3)=='cancelled'
assert stock()=={'z':4}
assert report(db)==[dict(sku='z',available=4,reserved=0)]
""",
    "replay": """seed()
from shop.orders import reserve, cancel
assert reserve(db,'id',iter([('z',2),('a',1),('z',2)]))=='placed'
assert reserve(db,'id',[('a',1),('z',4)])=='placed'
assert stock()=={'z':0,'a':1,'c':0}
error('conflict',place,db,'id','absent',99)
assert report(db)==[dict(sku='a',available=1,reserved=1),dict(sku='c',available=0,reserved=0),dict(sku='z',available=0,reserved=4)]
assert cancel(db,'id')==cancel(db,'id')=='cancelled'
assert reserve(db,'id',[('z',4),('a',1)])=='cancelled'
error('conflict',place,db,'id','a',1)
assert stock()=={'z':4,'a':2,'c':0}
""",
    "rollback": """seed()
from shop.orders import reserve, cancel
for q in (0, -1, True, 1.5, '1', None):
    error('invalid',reserve,db,'reuse',[('a',1),('z',q)])
error('invalid',reserve,db,'reuse',iter([]))
error('missing',cancel,db,'reuse')
for lines in [[('a',1),('z',5)],[('a',1),('missing',1)],[('a',1),('a',2)]]:
    error('stock',reserve,db,'reuse',lines)
    assert stock()=={'z':4,'a':2,'c':0}
assert place(db,'reuse','a',2)=='placed'
assert stock()['a']==0
""",
    "cli": """seed()
db.close()
def call(*args, code=0):
    p=subprocess.run([sys.executable,'-B','-m','shop',str(path),*args],capture_output=True,text=True,timeout=5)
    assert p.returncode==code and not p.stderr, (p.returncode,p.stderr)
    return json.loads(p.stdout)
assert call('reserve','one','[["a",2],["z",1]]')=='placed'
assert call('place','other','a','1',code=2)=={'error':'stock'}
assert call('report')[0]==dict(sku='a',available=0,reserved=2)
assert call('cancel','one')=='cancelled'
assert call('place','two','a','2')=='placed'
assert call('cancel','unknown',code=2)=={'error':'missing'}
""",
    "race": """from threading import Barrier
from concurrent.futures import ThreadPoolExecutor
seed()
def race(ids):
    gate=Barrier(len(ids))
    def work(i):
        connection=connect(path)
        try:
            gate.wait(timeout=3)
            return place(connection,i,'a',2)
        except ValueError as e: return str(e)
        finally: connection.close()
    with ThreadPoolExecutor(len(ids)) as pool:
        return list(pool.map(work,ids))
assert race(['same']*4)==['placed']*4
assert stock()['a']==0
from shop.orders import cancel
cancel(db,'same')
assert sorted(race(['o1','o2','o3','o4']))==['placed','stock','stock','stock']
assert stock()['a']==0
""",
}

# Independent state-machine checks, excluded from task definitions and prompts.
STRESS = """import random
from collections import Counter
from shop.orders import reserve, cancel
randomizer=random.Random(786)
init(db)
levels={'a':30,'b':25,'c':15,'d':0}
db.executemany('insert into stock values(?,?)',levels.items())
db.commit()
available=levels.copy()
orders={}
cancelled=set()
for step in range(250):
    if step%17==0:
        db.close()
        db=connect(path)
        init(db)
    key=str(randomizer.randrange(26))
    choice=randomizer.randrange(5)
    if choice==0:
        if key not in orders:
            error('missing',cancel,db,key)
        else:
            assert cancel(db,key)=='cancelled'
            if key not in cancelled:
                for sku,q in orders[key].items(): available[sku]+=q
                cancelled.add(key)
    else:
        lines=[(randomizer.choice('abcd'),randomizer.randrange(1,5)) for _ in range(randomizer.randrange(1,4))]
        if choice==1 and key in orders:
            lines=[(sku,1) for sku,q in orders[key].items() for _ in range(q)]
            randomizer.shuffle(lines)
        counts=Counter()
        for sku,q in lines: counts[sku]+=q
        if key in orders:
            if counts!=orders[key]: error('conflict',reserve,db,key,iter(lines))
            else: assert reserve(db,key,iter(lines))==('cancelled' if key in cancelled else 'placed')
        elif any(available[sku]<q for sku,q in counts.items()):
            error('stock',reserve,db,key,iter(lines))
        else:
            assert reserve(db,key,iter(lines))=='placed'
            orders[key]=counts
            for sku,q in counts.items(): available[sku]-=q
    assert stock()==available, step
    assert report(db)==[dict(sku=k,available=available[k],reserved=levels[k]-available[k]) for k in sorted(levels)], step
db.close()
"""
