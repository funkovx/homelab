"""Small monitoring archive. UTC epoch timestamps, WAN days in Moscow time."""
import charts
import datetime
import json
import math
import os
from pathlib import Path
import sqlite3
import time
import urllib.parse
import urllib.request

ROOT = Path('/var/lib/monitoring-archive')
TEXT = Path('/var/lib/prometheus/node-exporter/archive.prom')
WAN = Path('/var/lib/homelab-metrics/state.json')
# Restrict historical series to infrastructure and service health.
SELECTOR = ('{__name__=~"up|probe_success|probe_duration_seconds|node_load1|'
            'node_memory_MemAvailable_bytes|node_memory_MemTotal_bytes|'
            'node_filesystem_avail_bytes|pve_cpu_usage_ratio|pve_disk_usage_bytes|'
            'pve_memory_usage_bytes|homelab_router_cpu_load|homelab_router_connections|'
            'prometheus_tsdb_wal_storage_size_bytes",mountpoint=~"/|"}')
SCHEMA = """
CREATE TABLE IF NOT EXISTS wan(day TEXT PRIMARY KEY, first_ts REAL, last_ts REAL,
 rx INTEGER, tx INTEGER, longest_gap REAL, resets INTEGER);
CREATE TABLE IF NOT EXISTS gaps(start REAL PRIMARY KEY, end REAL, rx INTEGER, tx INTEGER);
CREATE TABLE IF NOT EXISTS last(id INTEGER PRIMARY KEY, ts REAL, rx INTEGER, tx INTEGER);
CREATE TABLE IF NOT EXISTS rollup(step INTEGER, t INTEGER, series TEXT,
 lo REAL, hi REAL, mean REAL, n INTEGER, PRIMARY KEY(step,t,series)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS cursor(t INTEGER);
"""

def record(db, ts, rx, tx):
    prev = db.execute('SELECT ts,rx,tx FROM last WHERE id=1').fetchone()
    if prev:
        t, a, b = prev
        if ts <= t:
            return
        day = datetime.datetime.fromtimestamp(ts-0.001, datetime.timezone(
            datetime.timedelta(hours=3))).date().isoformat()
        if ts-t > 300:
            db.execute('INSERT INTO gaps VALUES(?,?,?,?)',
                       (t,ts,rx-a if rx>=a else rx,tx-b if tx>=b else tx))
            db.execute('REPLACE INTO last VALUES(1,?,?,?)',(ts,rx,tx))
            return
        # Collector already handles physical resets. Also handle collector reset.
        db.execute("""INSERT INTO wan VALUES(?,?,?,?,?,?,?)
          ON CONFLICT(day) DO UPDATE SET last_ts=excluded.last_ts,
          rx=rx+excluded.rx, tx=tx+excluded.tx,
          longest_gap=max(longest_gap,excluded.longest_gap), resets=resets+excluded.resets""",
          (day,t,ts,rx-a if rx>=a else rx,tx-b if tx>=b else tx,ts-t,int(rx<a or tx<b)))
    db.execute('REPLACE INTO last VALUES(1,?,?,?)',(ts,rx,tx))

def aggregate(db, end):
    params = urllib.parse.urlencode(dict(query=SELECTOR+'[5m]', time=end))
    with urllib.request.urlopen('http://127.0.0.1:9090/api/v1/query?'+params,timeout=12) as res:
        rows = json.load(res)['data']['result']
    if not rows:
        db.execute('DELETE FROM cursor')
        db.execute('INSERT INTO cursor VALUES(?)',(end,))
        return
    for row in rows:
        values = [float(v) for _,v in row['values'] if math.isfinite(float(v))]
        if values:
            key = json.dumps(row['metric'],sort_keys=True,separators=(',',':'))
            db.execute('REPLACE INTO rollup VALUES(300,?,?,?,?,?,?)',
                       (end-300,key,min(values),max(values),sum(values)/len(values),len(values)))
    if end % 3600 == 0:
        db.execute("""REPLACE INTO rollup SELECT 3600,?,series,min(lo),max(hi),
            sum(mean*n)/sum(n),sum(n) FROM rollup WHERE step=300 AND t>=? AND t<?
            GROUP BY series""",(end-3600,end-3600,end))
        for step,days in [(300,30),(3600,365)]:
            db.execute('DELETE FROM rollup WHERE step=? AND t<?',(step,end-days*86400))
    db.execute('DELETE FROM cursor')
    db.execute('INSERT INTO cursor VALUES(?)',(end,))

def main():
    db = sqlite3.connect(ROOT/'history.sqlite')
    db.executescript(SCHEMA)
    now = int(time.time())
    wan = json.loads(WAN.read_text())['interfaces']['ether1']
    with db:
        record(db,wan['last_seen'],wan['total']['receive_bytes'],wan['total']['transmit_bytes'])
    if now-wan['last_seen']>300:
        raise RuntimeError('WAN stale')
    end = (now-45)//300*300
    last = db.execute('SELECT max(t) FROM cursor').fetchone()[0] or end-300
    if os.statvfs(ROOT).f_bavail*os.statvfs(ROOT).f_frsize < 2*1024**3:
        raise RuntimeError('Low disk space, only WAN saved')
    first = max(last+300,end-71*3600)
    for t in range(first,min(end,first+3300)+1,300):
        with db:
            aggregate(db,t)
        last = t
    db.executescript(charts.SCHEMA)
    checkpoint = db.execute('SELECT max(t) FROM chart_cursor').fetchone()[0] or end-300
    if checkpoint < end:
        with db:
            charts.collect(db,max(checkpoint+300,end-71*3600),end)
    tmp = TEXT.with_suffix('.tmp')
    tmp.write_text(f'homelab_archive_success_seconds {last}\n')
    tmp.chmod(0o644)
    tmp.replace(TEXT)

if __name__ == '__main__':
    main()
