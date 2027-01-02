import json,shutil,time,threading,webbrowser
from pathlib import Path
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from urllib.parse import urlparse,parse_qs
from . import core as c
HTML=(Path(__file__).parent/'web'/'index.html').read_text(encoding='utf8')
class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def handle(self):
  # Browser closed the connection (Windows: WinError 10053/10054)
  try:super().handle()
  except ConnectionError:pass
 def reply(self,obj,status=200,kind='application/json'):
  text=obj if isinstance(obj,str) else json.dumps(obj,ensure_ascii=False)
  self.send_response(status);self.send_header('Content-Type',kind+'; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(text.encode())
 def handle_request(self,post=False):
  if self.client_address[0] not in ('127.0.0.1','::1') or self.headers.get('Host','').split(':')[0] not in ('localhost','127.0.0.1') or (post and self.headers.get('X-DevMini')!='1'):
   self.send_error(403);return
  u=urlparse(self.path)
  if not post and u.path=='/':self.reply(HTML,kind='text/html');return
  if not post and u.path=='/api/stream':
   q=parse_qs(u.query);n=c.slug(q.get('n',[''])[0])
   if not n or not c.state(n).exists():self.send_error(404);return
   try:last=max(0,int(q.get('last',['0'])[0]))
   except ValueError:last=0
   seen=self.headers.get('Last-Event-ID','')
   if seen.isdigit():last=int(seen)
   if last>c.stream_seq.get(n,0):last=0
   self.send_response(200);self.send_header('Content-Type','text/event-stream; charset=utf-8');self.send_header('Cache-Control','no-cache');self.end_headers()
   try:
    until=time.monotonic()+50
    while time.monotonic()<until:
     events=c.stream_since(n,last)
     for event in events:
      last=event['id'];self.wfile.write(('id: '+str(last)+'\ndata: '+json.dumps(event,ensure_ascii=False)+'\n\n').encode())
     if not events:self.wfile.write(b': keepalive\n\n')
     self.wfile.flush();time.sleep(.5 if events else 2)
   except (BrokenPipeError,ConnectionResetError):pass
   return
  if not u.path.startswith('/api/'):self.reply({'error':'Not found'},404);return
  route=u.path[5:]
  if not post and route not in ('state','project','file','history','diff','stats'):self.reply({'error':'POST only'},405);return
  try:
   if post:
    length=int(self.headers.get('Content-Length','0'))
    if not 0<=length<=1000000:raise ValueError('Request too large')
    d=json.loads(self.rfile.read(length) or b'{}')
   else:d={k:v[0] for k,v in parse_qs(u.query).items()}
   if route=='state':result={'config':c.cfg(),'projects':[{'n':p.parent.name,'status':(x:=c.read(p))['status'],'start_at':x.get('start_at',0),'queued':x.get('queued',0)} for p in sorted(c.projects_root().glob('*/project.json'))]}
   elif route=='project':
    n=c.slug(d['n']);p=c.read(c.state(n));root=c.workspace(n);lf=c.directory(n)/'log.txt'
    result={**p,'path':str(root),'log':lf.read_text(encoding='utf8')[-15000:] if lf.exists() else '', 'files':sorted(c.local_files(n)),'times':{f:getattr(st:=(root/f).stat(),'st_birthtime',st.st_mtime) for f in c.local_files(n)},'activity':c.activity(n)}
   elif route=='file':result={'text':c.safe(c.workspace(c.slug(d['n'])),d['f']).read_text(encoding='utf8',errors='replace')[:100000]}
   elif route=='stats':result=c.stats(d.get('n'))
   elif route=='history':result={'history':c.history(c.slug(d['n']))}
   elif route=='diff':result={'text':c.diff(c.slug(d['n']),d['id'])}
   elif route=='restore':c.restore(d['n'],d['id']);result={'ok':True}
   elif route=='plan':c.approve_plan(d['n'],d['tasks'],d.get('test',''));result={'ok':True}
   elif route=='create':result={'n':c.create(d['name'],d['goal'],d.get('host',''),d.get('test',''),d.get('review_plan',False),d.get('when'))}
   elif route=='schedule':c.schedule(d['n'],d['when']);result={'ok':True}
   elif route=='start':c.start(d['n']);result={'ok':True}
   elif route=='test':c.set_test(d['n'],d['test']);result={'ok':True}
   elif route=='stop':c.stop(d['n']);result={'ok':True}
   elif route=='change':
    n=c.slug(d['n'])
    if n in c.running:raise ValueError('Stop project first')
    p=c.read(c.state(n));p['goal']+='\nChange: '+d['text'];p.update(tasks=[],round=0,approved=False,test='' if p.get('test_source')!='user' else p.get('test',''));c.save_project(n,p);c.start(n);result={'ok':True}
   elif route=='config':c.save_config(d['config']);result={'ok':True}
   elif route=='check':
    item=d['item']
    if d['type']=='endpoints':result={'msg':'Connection OK: '+str(len(c.catalog(item)['models']))+' models'}
    else:
     c.validate_host(item)
     rc,out=c.run_cmd(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=yes','-p',str(int(item['port'])),item['user']+'@'+item['host'],'echo OK; uname -a'],20)
     if rc:raise ValueError(out)
     result={'msg':'Connection OK\n'+out}
   elif route=='models':result={**c.catalog(d['item']),'busy':bool(c.running)}
   elif route=='load':c.load_model(d['item'],d['model']);result={'ok':True}
   elif route=='unload':c.unload_model(d['item'],d['instance_id']);result={'ok':True}
   else:self.reply({'error':'Not found'},404);return
   self.reply(result)
  except Exception as e:self.reply({'error':str(e)},400)
 def do_GET(self):self.handle_request()
 def do_POST(self):self.handle_request(True)
def main():
 if not shutil.which('git'):raise SystemExit('AI DevMini requires Git. Install it and make sure it is on PATH.')
 if not c.CONFIG.exists():c.atomic(c.CONFIG,c.DEFAULT)
 c.validate_config(c.cfg());c.projects_root().mkdir(parents=True,exist_ok=True)
 for f in c.projects_root().glob('*/project.json'):
  try:
   p=c.read(f)
   if p.get('status')=='running':c.start(f.parent.name)
  except (OSError,ValueError) as e:print('Resume error:',e)
 threading.Thread(target=c.scheduler,daemon=True).start()
 server=ThreadingHTTPServer(('127.0.0.1',8082),Handler)
 print('AI DevMini 2.5.3\nDashboard: http://127.0.0.1:8082 \n\nDO NOT CLOSE THIS CONSOLE WHEN RUNNING PROCESSES!');webbrowser.open('http://127.0.0.1:8082');server.serve_forever()
 