import ast
from collections import deque
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE=Path(__file__).resolve().parent.parent
CONFIG=BASE/'config.json'
PROJECTS=BASE/'projects'
DEFAULT=json.loads((BASE/'config.example.json').read_text(encoding='utf8'))
lock=threading.RLock()
running={}
stop_events={}
# Bounded in-memory stream. Never write generated text into the project state.
stream_lock=threading.RLock()
stream_events={}
stream_seq={}
stream_status={}
def emit(n,kind,**fields):
    n=slug(n)
    with stream_lock:
        seq=stream_seq.get(n,0)+1;stream_seq[n]=seq
        stream_events.setdefault(n,deque(maxlen=20000)).append({'id':seq,'type':kind,'time':time.time(),**fields})
        if kind in ('start','chunk','finish','error'):
            st=stream_status.setdefault(n,{})
            if kind=='start':st.update(role=fields.get('role'),endpoint=fields.get('endpoint'),model=fields.get('model'),started=time.time(),last=time.time(),chars=0,think=0,active=True)
            elif kind=='chunk':st.update(last=time.time(),chars=st.get('chars',0)+len(fields.get('text','')))
            elif kind=='thinking':st.update(last=time.time(),think=st.get('think',0)+len(fields.get('text','')))
            elif kind in ('finish','error'):st.update(last=time.time(),active=False)
def stream_since(n,last=0):
    n=slug(n)
    with stream_lock:return [e.copy() for e in stream_events.get(n,()) if e['id']>last]
def activity(n):
    with stream_lock:return dict(stream_status.get(slug(n),{}))

def stats(n=None):
    rows=[]
    for f in ([directory(n)/'stats.jsonl'] if n else projects_root().glob('*/stats.jsonl')):
        if not f.exists():continue
        for line in f.read_text(encoding='utf8').splitlines():
            try:rows.append(json.loads(line))
            except ValueError:pass
    rows.sort(key=lambda r:r['time'])
    return {'calls':len(rows),'tokens':sum(r['tokens'] for r in rows),'secs':sum(r['secs'] for r in rows),'recent':rows[-8:]}

def atomic(path,obj):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.devmini-')
    try:
        with os.fdopen(fd,'w',encoding='utf8') as f:
            json.dump(obj,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)

def read(path):return json.loads(Path(path).read_text(encoding='utf8'))
def cfg():return read(CONFIG)
def slug(s):return re.sub('[^a-z0-9_-]','-',str(s).lower().strip())[:40].strip('-')
def projects_root(path=None):
    if path is None:path=cfg().get('projects_dir','') if CONFIG.exists() else ''
    path=str(path or '').strip()
    if not path:return PROJECTS
    p=Path(path).expanduser()
    if not p.is_absolute():raise ValueError('Project path must be absolute or start with ~')
    return p
def directory(n):return projects_root()/slug(n)
def workspace(n):return directory(n)/'workspace'
def state(n):return directory(n)/'project.json'
def safe(root,name):
    root=Path(root).resolve();name=str(name)
    if not name or '\\' in name or Path(name).is_absolute() or '..' in Path(name).parts:raise ValueError('Unsafe file path')
    p=(root/name).resolve()
    if root not in p.parents or '.git' in [x.lower() for x in p.relative_to(root).parts]:raise ValueError('Unsafe file path')
    return p

def log(n,text):
    with lock:
        d=directory(n);d.mkdir(parents=True,exist_ok=True)
        with (d/'log.txt').open('a',encoding='utf8') as f:f.write(time.strftime('%Y-%m-%d %H:%M:%S ')+str(text)+'\n')
def save_project(n,p):
    with lock:atomic(state(n),p)
def validate_config(d):
    if not isinstance(d,dict):raise ValueError('Configuration must be an object')
    for key in ('endpoints','hosts'):
        if not isinstance(d.get(key),list):raise ValueError(key+' must be a list')
    if not d['endpoints']:raise ValueError('At least one endpoint required')
    for e in d['endpoints']:
        if not isinstance(e,dict) or not isinstance(e.get('name'),str) or not e['name'].strip():raise ValueError('Endpoint name required')
        url=e.get('url','')
        from urllib.parse import urlsplit
        u=urlsplit(url)
        if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:raise ValueError('Invalid endpoint URL')
        if not u.path.rstrip('/').endswith('/v1'):raise ValueError('Endpoint URL must end in /v1')
        for k in ('chars','timeout'):
            try:v=int(e.get(k,24000 if k=='chars' else 900))
            except (TypeError,ValueError):raise ValueError('Invalid '+k)
            if v<1000 if k=='chars' else v<1:raise ValueError('Invalid '+k)
        if not isinstance(e.get('roles',''),str) or not isinstance(e.get('models',''),str):raise ValueError('Invalid roles/models')
    for h in d['hosts']:
        if not isinstance(h,dict) or not all(isinstance(h.get(k),str) and h[k] for k in ('name','host','user')):raise ValueError('Invalid sandbox')
        validate_host(h)
    for k,minimum in (('max_tasks',1),('max_fixes',0)):
        if not minimum<=int(d.get(k,DEFAULT[k]))<=100:raise ValueError('Invalid '+k)
    if 'projects_dir' in d:projects_root(d['projects_dir'])
    return d

def validate_host(h):
        if not all(isinstance(h.get(k),str) for k in ('host','user')) or not re.fullmatch(r'[A-Za-z0-9_.-]+',h['host']) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*',h['user']):raise ValueError('Unsafe sandbox host/user')
        if h['host'].startswith('-'):raise ValueError('Unsafe sandbox host/user')
        if not 1<=int(h.get('port',22))<=65535:raise ValueError('Invalid SSH port')

def save_config(d):
    validate_config(d)
    with lock:
        if running and projects_root(d.get('projects_dir',''))!=projects_root():raise ValueError('Stop projects before moving project path')
        target=projects_root(d.get('projects_dir',''));target.mkdir(parents=True,exist_ok=True)
        atomic(CONFIG,d)

def request(url,data=None,timeout=20):
    req=urllib.request.Request(url,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=timeout) as r:return json.load(r)
def native_url(ep):return ep['url'].rstrip('/').removesuffix('/v1')+'/api/v1/models'
def catalog(ep):
    try:
        data=request(native_url(ep)).get('models')
        if isinstance(data,list):return {'native':True,'models':[{'id':m['key'],'loaded':[i['id'] for i in m.get('loaded_instances',[])]} for m in data if m.get('type')!='embedding' and 'embed' not in m['key'].lower()]}
    except (OSError,ValueError,KeyError):pass
    return {'native':False,'models':[{'id':m['id'],'loaded':[]} for m in request(ep['url'].rstrip('/')+'/models')['data'] if 'embed' not in m['id'].lower()]}
def models(ep):
    chosen=[m.strip() for m in ep.get('models','').split(',') if m.strip()]
    return chosen or [m['id'] for m in sorted(catalog(ep)['models'],key=lambda x:not x['loaded'])]
def load_model(ep,model):
    if not any(m['id']==model and m['loaded'] for m in catalog(ep)['models']):request(native_url(ep)+'/load',{'model':model},600)
def unload_model(ep,instance):request(native_url(ep)+'/unload',{'instance_id':instance},60)
def check(ev):
    if ev.is_set():raise InterruptedError('Stopped')
def chat(ep,system,prompt,model,ev,n=None):
    body={'model':model,'temperature':0.2,'stream':True,'messages':[{'role':'system','content':system},{'role':'user','content':prompt}]}
    if ep.get('reasoning'):body['reasoning_effort']=ep['reasoning']
    for attempt in range(2):
        req=urllib.request.Request(ep['url'].rstrip('/')+'/chat/completions',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        try:r=urllib.request.urlopen(req,timeout=max(30,int(ep.get('timeout',900))));break
        except urllib.error.HTTPError as e:
            if attempt==0 and e.code==400 and 'reasoning_effort' in body:body.pop('reasoning_effort');continue
            raise RuntimeError(f'HTTP {e.code}: '+e.read().decode('utf8','replace')[:500])
    with r:
        if 'event-stream' not in r.headers.get('Content-Type',''):
            text=json.load(r)['choices'][0]['message']['content']
            if n and text:emit(n,'chunk',text=text)
            return text
        chunks=[];done=False;finish=None
        for raw in r:
            check(ev);line=raw.decode('utf8','replace').strip()
            if not line.startswith('data:'):continue
            line=line[5:].strip()
            if line=='[DONE]':done=True;break
            part=json.loads(line)
            if part.get('error'):raise RuntimeError(str(part['error']))
            if part.get('choices'):
                choice=part['choices'][0];piece=(choice.get('delta') or {}).get('content') or ''
                delta=choice.get('delta') or {};thought=delta.get('reasoning_content') or delta.get('reasoning') or ''
                if n and thought:emit(n,'thinking',text=thought)
                chunks.append(piece)
                if n and piece:emit(n,'chunk',text=piece)
                finish=choice.get('finish_reason') or finish
        if not (done or finish) or finish=='length':raise RuntimeError('Incomplete LLM response')
        return ''.join(chunks)

def context(n,query,limit=24000):
    root=workspace(n);words=set(re.findall('[a-zA-Z_]{4,}',query.lower()))
    candidates=[]
    for p in root.rglob('*'):
        if not p.is_file() or {'.git','__pycache__','node_modules','.venv'}&set(p.relative_to(root).parts):continue
        rel=p.relative_to(root).as_posix()
        score=20*(rel.lower() in query.lower())+10*(p.name.lower() in query.lower())+sum(w in rel.lower() for w in words)
        if p.suffix=='.py':
            try:
                tree=ast.parse(p.read_text(encoding='utf8'))
                imports={a.name.split('.')[0] for node in ast.walk(tree) if isinstance(node,ast.Import) for a in node.names}
                imports|={node.module.split('.')[0] for node in ast.walk(tree) if isinstance(node,ast.ImportFrom) and node.module}
                score+=sum(3 for word in words if word in imports)
            except (OSError,UnicodeError,SyntaxError):pass
        candidates.append((score,rel,p))
    memory=directory(n)/'memory.txt';head='PROJECT MEMORY:\n'+memory.read_text(encoding='utf8')[-min(4000,limit//5):]+'\n' if memory.exists() else ''
    chunks=[];shown=set();omitted=[];size=len(head)
    for _,rel,p in sorted(candidates,key=lambda x:(-x[0],x[1])):
        try:
            if p.stat().st_size>limit*4:raise ValueError('large')
            content=p.read_text(encoding='utf8')
            if '\0' in content:raise ValueError('binary')
            block=f'=== FILE: {rel} ===\n{content}\n=== END ===\n'
            if size+len(block)+1000>limit:raise ValueError('budget')
        except (OSError,UnicodeError,ValueError):omitted.append(rel);continue
        chunks.append(block);shown.add(rel);size+=len(block)
    return head+'NOT SHOWN: '+', '.join(omitted)[:900]+'\n'+'\n'.join(chunks),shown

def clip(text,limit):
    if len(text)<=limit:return text
    mark='\n[... older text omitted ...]\n';head=limit//4
    return text[:head]+mark+text[-max(1,limit-head-len(mark)):]
def llm(n,role,system,prompt,ev,query=None,goal=None):
    conf=cfg();eps=conf['endpoints'];preferred=[e for e in eps if role in [x.strip() for x in e.get('roles','').split(',')]]
    order=preferred if conf.get('strict_roles') else preferred+[e for e in eps if e not in preferred]
    errors=[]
    def failed(ep,ex):errors.append(f'{ep.get("name")}: {ex}');log(n,errors[-1])
    for ep in order:
        check(ev)
        try:
            options=models(ep)
            # Without a selection, do not load every model on the server one after another.
            if not ep.get('models','').strip():options=options[:3]
            cap=max(2000,int(ep.get('chars',24000)));sys=system+'\n'+(conf.get('prompts') or {}).get(role,'')
            room=max(1000,(cap-len(sys))*3//5);text=prompt
            # Shorten the goal first, so that task and feedback survive.
            if goal is not None:text='Goal: '+clip(goal,max(room//4,room-len(prompt)-7))+'\n'+prompt
            if len(text)>room:log(n,f'Warning: prompt for {role} shortened from {len(text)} to {room} characters')
            text=text[:room];shown=set()
            if query is not None:
                files,shown=context(n,query,max(1000,cap-len(sys)-len(text)-100));text+='\n'+files
        except Exception as e:failed(ep,e);continue
        for model in options:
            check(ev)
            try:
                log(n,f'{role}: {ep["name"]} / {model}')
                emit(n,'start',role=role,endpoint=ep['name'],model=model)
                try:answer=chat(ep,sys,text,model,ev,n)
                except Exception as ex:
                    emit(n,'error',message=str(ex));raise
                emit(n,'finish',role=role)
                a=activity(n)
                row={'time':time.time(),'role':role,'endpoint':ep['name'],'secs':time.time()-a['started'],'tokens':(a.get('chars',0)+a.get('think',0))//4,'used':len(sys)+len(text),'cap':cap}
                with (directory(n)/'stats.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(row)+'\n')
                answer=re.sub(r'<think>.*?</think>','',answer,flags=re.S).strip()
                with (directory(n)/'answers.log').open('a',encoding='utf8') as f:f.write(f'\n## {role} {model}\n{answer}\n')
                return answer,shown
            except InterruptedError:raise
            # Endpoint unreachable or timed out: go to the next endpoint.
            except OSError as e:failed(ep,e);break
            except Exception as e:failed(ep,e)
    raise RuntimeError('LLM unavailable: '+'; '.join(errors))

BLOCK=re.compile(r'^=== (?:(FILE|EDIT): ([^\n]+?) ===[ \t]*\n(.*?)\n=== END ===|DELETE: ([^\n]+?) ===[ \t]*$|RENAME: ([^\n]+?) -> ([^\n]+?) ===[ \t]*$)',re.S|re.M)
HUNK=re.compile(r'^<<<<<<< SEARCH\n(.*?)\n=======\n(.*?)^>>>>>>> REPLACE[ \t]*$',re.S|re.M)
CODER="""Output only file operation blocks, no Markdown fences.
=== FILE: relative/path ===
full content
=== END ===
=== EDIT: relative/path ===
<<<<<<< SEARCH
unique exact existing text
=======
replacement text
>>>>>>> REPLACE
=== END ===
=== DELETE: relative/path ===
=== RENAME: old/path -> new/path ==="""

def write_code(n,output,shown=None):
    matches=list(BLOCK.finditer(output))
    if not matches:raise ValueError('No valid file blocks')
    if re.search(r'^=== (FILE|EDIT|DELETE|RENAME):',BLOCK.sub('',output),re.M):raise ValueError('Malformed block')
    if re.search(r'^=== END ===[ \t]*\r?$',BLOCK.sub('',output),re.M):raise ValueError('Stray === END === line: file content must not contain this marker line')
    root=workspace(n).resolve();changed={};actions=[]
    def resolve(rel):
        p=safe(root,rel.strip());return p,p.relative_to(root).as_posix()
    def current(p):
        if p in changed:
            if changed[p] is None:raise ValueError('File deleted')
            return changed[p]
        if not p.exists():raise ValueError('File does not exist: '+str(p))
        return p.read_bytes()
    def protect(p,rel):
        if shown is not None and p.exists() and rel not in shown:raise ValueError('File not shown to model: '+rel)
    for m in matches:
        kind,path,body,delete,old,new=m.groups()
        if delete:
            p,rel=resolve(delete);protect(p,rel);current(p);changed[p]=None;actions.append('Deleted '+rel)
        elif old:
            p,rel=resolve(old);q,target=resolve(new);protect(p,rel)
            if q.exists() or q in changed:raise ValueError('Rename target exists')
            changed[q]=current(p);changed[p]=None;actions.append('Renamed '+rel+' -> '+target)
        else:
            p,rel=resolve(path);protect(p,rel)
            if kind=='FILE':changed[p]=(body.rstrip('\n')+'\n').encode('utf8')
            else:
                raw=current(p);text=raw.decode('utf8').replace('\r\n','\n')
                hunks=list(HUNK.finditer(body+'\n'))
                if not hunks or HUNK.sub('',body+'\n').strip():raise ValueError('Malformed edit '+rel)
                for h in hunks:
                    search,replacement=h.groups()
                    if not search or text.count(search)!=1:raise ValueError('SEARCH must match exactly once in '+rel)
                    text=text.replace(search,replacement.rstrip('\n'),1)
                changed[p]=text.replace('\n','\r\n').encode('utf8') if b'\r\n' in raw else text.encode('utf8')
            actions.append(kind+' '+rel)
    # Stage all new content before touching the workspace, then restore all originals on failure.
    originals={p:(p.read_bytes() if p.exists() else None) for p in changed}
    stage={};applied=[]
    try:
        for p,data in changed.items():
            if data is not None:
                p.parent.mkdir(parents=True,exist_ok=True)
                fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.devmini-stage-')
                with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
                stage[p]=tmp
        for p,data in sorted(changed.items(),key=lambda x:x[1] is not None):
            if data is None:p.unlink(missing_ok=True)
            else:os.replace(stage[p],p)
            applied.append(p)
    except Exception:
        for p in reversed(applied):
            original=originals[p]
            if original is None:p.unlink(missing_ok=True)
            else:
                fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.devmini-rollback-')
                with os.fdopen(fd,'wb') as f:f.write(original)
                os.replace(tmp,p)
        raise
    finally:
        for tmp in stage.values():
            if os.path.exists(tmp):os.unlink(tmp)
    for action in actions:log(n,action)
    return len(actions)

def git_out(n,*args):
    root=workspace(n)
    if args[0]!='init' and not (root/'.git').exists():raise ValueError('Git repository missing')
    p=subprocess.run(['git','-C',str(root),'-c','core.quotepath=false',*args],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
    if p.returncode:raise ValueError(p.stderr.strip() or 'Git failed')
    return p.stdout
def stage(n):
    git_out(n,'add','-A')
    # Also version files hidden by .gitignore (e.g. .env), but not dependency or cache folders.
    skip={'__pycache__','node_modules','.venv'}
    ignored=[f for f in git_out(n,'ls-files','-z','-o','-i','--exclude-standard').split('\0') if f and not skip&set(f.split('/'))]
    for i in range(0,len(ignored),50):git_out(n,'add','-f','--',*[':(literal)'+f for f in ignored[i:i+50]])
def snapshot(n,label):
    try:
        with lock:
            if not (workspace(n)/'.git').exists():
                git_out(n,'init');git_out(n,'config','user.name','DevMini');git_out(n,'config','user.email','devmini@localhost')
            stage(n);git_out(n,'commit','--allow-empty','-m',label)
            commit=git_out(n,'rev-parse','HEAD').strip();p=read(state(n));memory=directory(n)/'memory.txt'
            records=read(directory(n)/'snapshots.json') if (directory(n)/'snapshots.json').exists() else {}
            records[commit]={k:p.get(k) for k in ('goal','tasks','test','test_source','round','approved')}
            records[commit]['memory']=memory.read_text(encoding='utf8') if memory.exists() else ''
            atomic(directory(n)/'snapshots.json',records)
            return True
    except (OSError,ValueError,subprocess.TimeoutExpired) as e:log(n,'Snapshot: '+str(e));return False
def history(n):
    try:
        return [dict(zip(('id','time','label'),line.split('\t',2))) for line in git_out(n,'log','-200','--date=format:%Y-%m-%d %H:%M:%S','--format=%H%x09%ad%x09%s').splitlines()]
    except (OSError,ValueError):return []
def known(n,commit):
    if commit not in {h['id'] for h in history(n)}:raise ValueError('Unknown snapshot')
def diff(n,commit):
    if commit=='working':
        stage(n);out=git_out(n,'diff','--cached','--no-color')
    else:known(n,commit);out=git_out(n,'show','--format=','--no-color',commit)
    return out[:200000]
def restore(n,commit):
    n=slug(n)
    with lock:
        if n in running:raise ValueError('Stop project first')
        known(n,commit)
        if not snapshot(n,'before restore'):raise ValueError('Cannot snapshot current state')
        git_out(n,'read-tree','--reset','-u',commit)
        records=read(directory(n)/'snapshots.json');saved=dict(records.get(commit,{}))
        p=read(state(n))
        if saved:
            (directory(n)/'memory.txt').write_text(saved.pop('memory',''),encoding='utf8');p.update(saved)
        p['status']='stopped';save_project(n,p);snapshot(n,'restored '+commit[:7])
def local_files(n):
    root=workspace(n)
    return {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_file() and '.git' not in p.relative_to(root).parts}
def run_cmd(args,timeout=240):
    try:
        p=subprocess.run(args,stdin=subprocess.DEVNULL,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=timeout)
        return p.returncode,(p.stdout+p.stderr)[-7000:]
    except subprocess.TimeoutExpired:return 124,'Time limit exceeded'
def remote_test(n,p,host,ev):
    check(ev);userhost=host['user']+'@'+host['host'];port=str(int(host.get('port',22)))
    opts=['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=yes']
    # Fresh per-run directory. Existing project directories are never removed.
    dest='devmini-sandbox/'+slug(n)+'/run-'+uuid.uuid4().hex
    quoted=shlex.quote(dest)
    rc,out=run_cmd(['ssh',*opts,'-p',port,userhost,'mkdir -p -- '+quoted],30)
    if rc:raise RuntimeError('Sandbox unavailable (SSH): '+out)
    try:
        check(ev)
        with tempfile.TemporaryDirectory() as tmp:
            upload=Path(tmp)/'upload'
            shutil.copytree(workspace(n),upload,ignore=shutil.ignore_patterns('.git'),ignore_dangling_symlinks=True)
            rc,out=run_cmd(['scp','-r',*opts,'-P',port,str(upload)+'/.',userhost+':'+dest+'/'],120)
        if rc:raise RuntimeError('Sandbox upload failed (SCP): '+out)
        check(ev)
        command='cd -- '+quoted+' && timeout 180 bash -c '+shlex.quote(p['test'])+'; echo "devmini-rc=$?" >&2'
        rc,out=run_cmd(['ssh',*opts,'-p',port,userhost,command],210)
        found=re.findall(r'devmini-rc=(\d+)',out)
        if found:rc=int(found[-1])
        elif rc!=124:raise RuntimeError('Sandbox connection lost: '+out)
        return rc==0,f'Exit {rc}\n'+re.sub(r'devmini-rc=\d+\n?','',out)
    finally:
        # Directory name is internally generated; never accept user paths for deletion.
        rc,out=run_cmd(['ssh',*opts,'-p',port,userhost,'rm -rf -- '+quoted],30)
        if rc:log(n,'Sandbox cleanup failed: '+out)
def new_task(x):
    x=x if isinstance(x,dict) else {'text':x}
    return {'text':' '.join(str(x.get('text','')).split()),'files':[str(f) for f in x.get('files',[]) if str(f).strip()],'done':False}
def code(n,prompt,query,ev,goal=None):
    error=''
    for attempt in range(3):
        answer,shown=llm(n,'coder',CODER,prompt+error,ev,query,goal)
        try:return write_code(n,answer,shown)
        except ValueError as e:
            log(n,f'Coder attempt {attempt+1}: {e}')
            if attempt==2:raise
            error='\nPrevious output rejected: '+str(e)
def pipeline(n,ev):
    p=read(state(n))
    def persist(status=None):
        if status:p['status']=status
        save_project(n,p)
    try:
        persist('running');check(ev)
        if not p['tasks']:
            limit=int(cfg().get('max_tasks',6))
            answer,_=llm(n,'planner','Return only JSON {"tasks":[{"text":"...","files":["..."]}],"test":"shell command"}. The test must end on its own, need no input or running server, and use only files that exist or that your tasks create. Use an empty test if unsure. At most '+str(limit)+' tasks.','Existing files: '+', '.join(sorted(local_files(n)))[:4000],ev,p['goal'],p['goal'])
            match=re.search(r'\{.*\}',answer,re.S)
            if not match:raise ValueError('Planner returned no JSON')
            plan=json.loads(match.group());p['tasks']=[new_task(t) for t in plan['tasks'][:limit]]
            if not p['tasks']:raise ValueError('Empty plan')
            if not p.get('test'):p['test']=str(plan.get('test',''));p['test_source']='planner'
            p['approved']=False;persist()
        if p.get('review_plan') and not p.get('approved'):persist('plan ready');return
        for i,task in enumerate(p['tasks']):
            if task['done']:continue
            check(ev)
            if not snapshot(n,'before task '+str(i+1)):raise RuntimeError('Cannot create safety snapshot')
            brief='Task: '+task['text']+'\nFiles: '+', '.join(task.get('files',[]))
            focus='Goal: '+p['goal']+'\n'+brief;base=brief
            others='\n'.join('- '+t['text'] for j,t in enumerate(p['tasks']) if j!=i and not t['done'])
            scope='\nLater tasks (do not report their content as missing):\n'+others if others else ''
            for review_round in range(3):
                code(n,brief,focus,ev,p['goal'])
                changes=diff(n,'working')
                review,_=llm(n,'reviewer','Inspect the actual diff and project context. Judge only the current task. Report only defects that break its requirements or make the code fail. Ignore cosmetics, optional improvements and work of later tasks. Reply exactly OK if there are no such defects, otherwise list them briefly.',brief+scope+('\nNOTE: the diff is incomplete.' if len(changes)>15000 else '')+'\nACTUAL DIFF:\n'+changes[:15000],ev,focus,p['goal'])
                if re.fullmatch(r'[\s*_`"\x27]*OK[\s*_`"\x27.!]*',review,re.I):break
                if review_round==2:raise RuntimeError('Review failed after 3 rounds: '+review[:500])
                brief=base+'\nFix these reviewer findings: '+review
            task['done']=True;persist()
            with (directory(n)/'memory.txt').open('a',encoding='utf8') as f:f.write('Task completed: '+task['text']+'\n')
            snapshot(n,'task '+str(i+1)+': '+task['text'][:60])
        host=next((h for h in cfg()['hosts'] if h['name']==p.get('host')),None)
        if not host or not p.get('test'):persist('done (untested)');return
        previous=None
        while True:
            check(ev);ok,result=remote_test(n,p,host,ev);log(n,result)
            if ok:snapshot(n,'tests passed');persist('done');return
            # An unconfirmed test may itself be wrong: do not keep rewriting code for it.
            if p.get('test_source')!='user':
                code_=result.split('\n',1)[0]
                same=re.sub(r'run-[0-9a-f]{32}|\d+','#',result)
                if code_ in ('Exit 124','Exit 126','Exit 127') or same==previous:
                    log(n,'The planner test command looks broken (hangs, cannot run, or same failure again). Edit or clear the test command, then press Start.')
                    persist('failed');return
                previous=same
            if p['round']>=int(cfg().get('max_fixes',5)):persist('failed');return
            p['round']+=1;persist()
            if not snapshot(n,'before fix '+str(p['round'])):raise RuntimeError('Snapshot failed')
            code(n,'Fix failed test:\n'+result,result,ev,p['goal'])
            snapshot(n,'fix '+str(p['round']))
    except InterruptedError:persist('stopped')
    except Exception as e:log(n,'ERROR: '+str(e));persist('error')
    finally:
        with lock:running.pop(n,None);stop_events.pop(n,None)
def start(n):
    n=slug(n)
    with lock:
        if n in running:return
        p=read(state(n))
        if p.get('status')=='plan ready' and not p.get('approved'):raise ValueError('Approve plan first')
        p['status']='running';save_project(n,p)
        ev=threading.Event();stop_events[n]=ev
        thread=threading.Thread(target=pipeline,args=(n,ev),daemon=True);running[n]=thread;thread.start()
def stop(n):
    n=slug(n)
    with lock:
        if n in stop_events:stop_events[n].set()
        elif state(n).exists():
            p=read(state(n))
            if p['status'] in ('queued','scheduled'):p['status']='stopped';save_project(n,p)
def schedule(n,when):
    n=slug(n);when=float(when or 0)
    with lock:
        if n in running:raise ValueError('Already running')
        p=read(state(n))
        if p['status']=='plan ready':raise ValueError('Approve plan first')
        if when and when<time.time()-60:raise ValueError('Start time in past')
        p.update(status='scheduled' if when else 'queued',start_at=when,queued=time.time());save_project(n,p)
def next_due():
    with lock:
        if running:return
        due=[]
        for f in projects_root().glob('*/project.json'):
            try:p=read(f)
            except (OSError,ValueError):continue
            if p.get('status')=='queued':due.append((1,p.get('queued',0),f.parent.name))
            elif p.get('status')=='scheduled' and p.get('start_at',0)<=time.time():due.append((0,p['start_at'],f.parent.name))
        if due:start(min(due)[2])
def scheduler():
    while True:
        try:next_due()
        except Exception as e:print('Scheduler:',e)
        time.sleep(5)
def approve_plan(n,tasks,test):
    n=slug(n)
    with lock:
        if n in running:raise ValueError('Project running')
        p=read(state(n))
        if p['status']!='plan ready':raise ValueError('No plan awaiting approval')
        parsed=[]
        for t in tasks:
            t=' '.join(str(t).split())
            if not t:continue
            m=re.search(r'\s*\[files:([^\]]*)\]$',t)
            parsed.append(new_task({'text':t[:m.start()],'files':[x.strip() for x in m.group(1).split(',')]} if m else t))
        if not parsed:raise ValueError('Empty plan')
        p.update(tasks=parsed,test=str(test).strip(),test_source='user',approved=True,status='approved');save_project(n,p);start(n)
def set_test(n,test):
    n=slug(n)
    with lock:
        if n in running:raise ValueError('Stop project first')
        p=read(state(n));p.update(test=str(test).strip(),test_source='user',round=0)
        if p.get('status')!='plan ready':p['status']='stopped'
        save_project(n,p)
def create(name,goal,host='',test='',review_plan=False,when=None):
    n=slug(name)
    if not n or not str(goal).strip() or state(n).exists():raise ValueError('Invalid name or goal')
    if when is not None:
        when=float(when)
        if when and when<time.time()-60:raise ValueError('Start time in past')
    root=workspace(n);root.mkdir(parents=True)
    (root/'README.md').write_text('# '+name.strip()+'\n\n'+goal.strip()+'\n',encoding='utf8')
    (root/'.gitignore').write_text('__pycache__/\n*.pyc\n.venv/\nnode_modules/\n.env\n*.log\n',encoding='utf8')
    save_project(n,{'goal':goal,'host':host,'test':test,'test_source':'user' if test.strip() else '','tasks':[],'round':0,'status':'new','created':time.time(),'review_plan':bool(review_plan)})
    if when is None:start(n)
    else:schedule(n,when)
    return n
