"""Read-only Prometheus-compatible Grafana endpoint. No SQL or URLs accepted from clients."""
import datetime
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
import sqlite3
import threading
import urllib.parse
from charts import QUERIES

DAY = 86400
DB = 'file:/data/history.sqlite?mode=ro'
LIMIT = threading.BoundedSemaphore(3)
TAG = re.compile(r'\s*# archive:(\w+):(\d+)\s*$')

def seconds(value):
    try:
        return float(value)
    except ValueError:
        return datetime.datetime.fromisoformat(value.replace('Z','+00:00')).timestamp()

def read_chart(panel, start, end, duration):
    step = 3600 if duration > 30*DAY else 300
    result = []
    with sqlite3.connect(DB, uri=True, timeout=4) as db:
        db.execute('PRAGMA query_only=ON')
        for sid, labels in db.execute('SELECT id,labels FROM chart_series WHERE panel=?',(panel,)):
            values = []
            def append(resolution, left):
                for t,v in db.execute('SELECT t,value FROM chart WHERE id=? AND step=? AND t>=? AND t<=? ORDER BY t',
                                      (sid,resolution,left,end)):
                    if values and t-values[-1][0]>resolution*1.5:
                        values.append([values[-1][0]+resolution,'NaN'])
                    values.append([t,str(v)])
            append(step,start)
            if step == 3600:
                append(300,max(start,int(end//3600)*3600+1))
            if values:
                result.append(dict(metric=json.loads(labels),values=values))
    return dict(status='success',data=dict(resultType='matrix',result=result))

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def send(self, code, payload):
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def serve(self):
        path = urllib.parse.urlsplit(self.path)
        if path.path not in ('/api/v1/query','/api/v1/query_range','/api/v1/status/buildinfo',
                             '/api/v1/status/config','/api/v1/metadata','/api/v1/labels',
                             '/api/v1/label/__name__/values','/api/v1/series','/api/v1/query_exemplars'):
            return self.send(404,b'{}')
        length = int(self.headers.get('Content-Length','0'))
        if not 0 <= length <= 65536:
            return self.send(413,b'{}')
        params = urllib.parse.parse_qs(path.query+'&'+self.rfile.read(length).decode(),max_num_fields=100)
        expr = params.get('query',[''])[0]
        tag = TAG.search(expr)
        if tag:
            panel, duration = tag[1],int(tag[2])
            # Grafana may interpolate a fractional duration like 4m49.2s.
            # PromQL expects integer components, e.g. 4m49200ms.
            params['query']=[re.sub(r'(\d+\.\d+)s(?=\])',
                lambda m:str(round(float(m[1])*1000))+'ms',expr[:tag.start()])]
            if panel in QUERIES and path.path.endswith('/query_range') and duration>3*DAY:
                start,end = [seconds(params[k][0]) for k in ('start','end')]
                payload = read_chart(panel,start,end,duration)
                print('sqlite',panel,duration,len(payload['data']['result']),flush=True)
                return self.send(200,json.dumps(payload,separators=(',',':')).encode())
            print('prometheus',panel,duration,flush=True)
        conn = http.client.HTTPConnection('prometheus',9090,timeout=25)
        try:
            conn.request('GET',path.path+'?'+urllib.parse.urlencode(params,doseq=True))
            r = conn.getresponse()
            self.send(r.status,r.read())
        finally:
            conn.close()

    def do_GET(self):
        with LIMIT:
            try:
                self.serve()
            except (ValueError,KeyError,IndexError):
                self.send(400,b'{}')
            except (OSError,sqlite3.Error,http.client.HTTPException) as e:
                print(type(e).__name__,flush=True)
                self.send(502,b'{"status":"error","error":"Archive unavailable"}')
    do_POST = do_GET

if __name__ == '__main__':
    ThreadingHTTPServer.request_queue_size = 64
    ThreadingHTTPServer(('0.0.0.0',9091),Handler).serve_forever()
