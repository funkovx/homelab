"""Materialize dashboard PromQL at five-minute boundaries in the existing SQLite archive."""
import json
import math
from pathlib import Path
import urllib.parse
import urllib.request

QUERIES = json.loads(Path(__file__).with_name('queries.json').read_text())
SCHEMA = """
CREATE TABLE IF NOT EXISTS chart_series(id INTEGER PRIMARY KEY, panel TEXT, labels TEXT, UNIQUE(panel,labels));
CREATE TABLE IF NOT EXISTS chart(id INTEGER, step INTEGER, t INTEGER, value REAL,
 PRIMARY KEY(id,step,t)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS chart_cursor(t INTEGER);
"""

def fetch(base, expr, start, end):
    params = urllib.parse.urlencode(dict(query=expr, start=start, end=end, step=300))
    with urllib.request.urlopen(base+'/api/v1/query_range?'+params,timeout=30) as r:
        return json.load(r)['data']['result']

def collect(db, start, end, base='http://127.0.0.1:9090'):
    # Do not backfill vector(0) across periods with no scrapes.
    times = {int(t) for row in fetch(base,'count(up)',start,end) for t,v in row['values']}
    for panel,expr in QUERIES.items():
        expr = expr.replace('$__rate_interval','5m').replace('$__interval','5m')
        # A renamed VM may have two names inside the PromQL lookback.
        expr = expr.replace('group_left(name) pve_guest_info',
            'group_left(name) (topk by(id) (1,timestamp(pve_guest_info)) > bool 0)')
        for row in fetch(base,expr,start,end):
            labels = json.dumps(row['metric'],sort_keys=True,separators=(',',':'))
            db.execute('INSERT OR IGNORE INTO chart_series(panel,labels) VALUES(?,?)',(panel,labels))
            sid = db.execute('SELECT id FROM chart_series WHERE panel=? AND labels=?',(panel,labels)).fetchone()[0]
            db.executemany('REPLACE INTO chart VALUES(?,300,?,?)',
                ((sid,int(t),float(v)) for t,v in row['values'] if int(t) in times and math.isfinite(float(v))))
    if end//3600 > (start-1)//3600:
        db.execute("""REPLACE INTO chart SELECT id,3600,((t-1)/3600+1)*3600,
          CASE WHEN panel LIKE 'schedule_parser_23_%' THEN sum(value) ELSE avg(value) END
          FROM chart JOIN chart_series USING(id) WHERE step=300 AND t>? AND t<=?
          GROUP BY id,(t-1)/3600""",((start-1)//3600*3600,end//3600*3600))
        for step,days in ((300,30),(3600,365)):
            db.execute('DELETE FROM chart WHERE step=? AND t<?',(step,end-days*86400))
    db.execute('DELETE FROM chart_cursor')
    db.execute('INSERT INTO chart_cursor VALUES(?)',(end,))
