"""Private local dashboard; no credential-bearing worker environment required."""
import base64
import hmac
import json
import os
import secrets
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .state import Blocked

STYLE = """
*{box-sizing:border-box}body{margin:0;background:#0b1017;color:#edf2f7;font:15px/1.55 system-ui,sans-serif}main{max-width:1150px;margin:auto;padding:30px 22px}header,.row{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}h1{font-size:26px;margin:0}h2{font-size:18px}p{color:#9aaabd}section{background:#121b27;border:1px solid #263242;border-radius:12px;padding:20px;margin:18px 0}button{background:#1b293a;color:#edf2f7;border:1px solid #344253;border-radius:8px;padding:10px 15px;cursor:pointer;font:inherit}button.primary{background:#a3e9ba;color:#12321e}button:disabled{opacity:.5;cursor:not-allowed}a{color:#89b9ff}#status{font-size:21px;font-weight:650}#event-list,#project-list{display:grid;gap:10px}.event{background:#101722;padding:12px;border-radius:8px;overflow-wrap:anywhere}.muted,small{color:#9aaabd}.project{border-bottom:1px solid #263242;padding:12px 0}#message{color:#eac67e}.badge{border-radius:50%;width:11px;height:11px;display:inline-block;background:#9aaabd;margin-right:8px}.running{background:#a3e9ba}.stale,.blocked,.paused{background:#eac67e}.failed{background:#f9a1a1}
"""
SCRIPT = """
const $=id=>document.getElementById(id);let state=null;const csrf=document.querySelector('meta[name=csrf]').content;
function add(parent,tag,text,cls){const e=document.createElement(tag);e.textContent=text??'';if(cls)e.className=cls;parent.append(e);return e}
function link(parent,url,label){try{const u=new URL(url);if(u.protocol==='https:'&&u.hostname==='github.com'&&!u.username&&!u.password){const a=add(parent,'a',label);a.href=u.href;a.target='_blank';a.rel='noopener noreferrer'}}catch{}}
function time(t){return t?new Date(t).toLocaleString():'Not recorded'}
function render(){const r=state.run||{},running=r.status==='running',stale=running&&Date.now()-Date.parse(r.heartbeat)>300000;const status=stale?'stale':running?'running':state.paused?'paused':r.status==='completed'||!r.status?'idle':r.status;
$('status').textContent='';const dot=add($('status'),'span','','badge '+status);add($('status'),'span',status.toUpperCase());
$('task').textContent=running?(r.role+' · '+r.task):(r.summary||'Waiting for the next cycle');
$('heartbeat').textContent='Last heartbeat: '+time(r.heartbeat)+' · Last finished: '+time(r.finished);
$('schedule').textContent='Timer: '+(state.timer||'Not observed');
$('start').disabled=running||state.paused;$('pause').textContent=state.paused?'Resume studio':'Pause studio';$('recover').hidden=!stale;
$('project-list').replaceChildren();for(const p of state.projects){const box=add($('project-list'),'div','','project');add(box,'strong',p.title+' · '+p.phase);add(box,'p',p.problem);link(box,'https://github.com/'+p.repo,'Repository');if(p.pr){add(box,'span',' · ');link(box,'https://github.com/'+p.repo+'/pull/'+p.pr,'Pull request')}if(p.release){add(box,'span',' · ');link(box,p.release,'Release')}}if(!state.projects.length)add($('project-list'),'p','No project has started.');
$('event-list').replaceChildren();for(const e of state.events){const box=add($('event-list'),'div','','event');add(box,'strong',e.role+' · '+e.kind);add(box,'small',' · '+time(e.at));add(box,'div',e.summary);if(e.evidence)link(box,e.evidence,'Evidence')}}
async function refresh(){try{const r=await fetch('/api/state',{cache:'no-store'});if(!r.ok)throw Error('State unavailable');state=await r.json();render()}catch(e){$('message').textContent=e.message}}
async function action(path){try{const r=await fetch(path,{method:'POST',headers:{'Content-Type':'application/json','X-Studio-CSRF':csrf},body:'{}'});const v=await r.json();$('message').textContent=v.message||'Request completed';await refresh()}catch(e){$('message').textContent='Request failed; refresh status.'}}
$('start').onclick=()=>action('/api/run');$('pause').onclick=()=>action(state.paused?'/api/resume':'/api/pause');$('recover').onclick=()=>{if(confirm('Confirm the previous process has stopped. Recovery cannot cancel a running process.'))action('/api/recover')};$('refresh').onclick=refresh;refresh();setInterval(refresh,15000);
"""
def serve(state):
    password=os.getenv("STUDIO_PASSWORD","")
    if len(password)<20:
        raise Blocked("Set a unique dashboard password of at least 20 characters.")
    port=int(os.getenv("STUDIO_PORT","8765"))
    if not 1024<=port<=65535:
        raise Blocked("Invalid dashboard port.")
    csrf=secrets.token_urlsafe(32)
    expected=("owner:"+password).encode()
    hosts={f"127.0.0.1:{port}",f"localhost:{port}"}
    origins={"http://"+x for x in hosts}
    def systemctl(*args):
        # Fixed argument arrays only. Never shell-expand request data.
        try:
            return subprocess.run(["systemctl","--user",*args],capture_output=True,text=True,timeout=8,check=False)
        except (OSError,subprocess.TimeoutExpired):
            return None
    class Handler(BaseHTTPRequestHandler):
        server_version="AkimboStudio"
        def log_message(self,*args): pass
        def auth(self):
            if self.headers.get("Host") not in hosts:
                self.send_error(403);return False
            raw=self.headers.get("Authorization","")
            try:
                supplied=base64.b64decode(raw[6:],validate=True) if raw.startswith("Basic ") else b""
            except ValueError:
                supplied=b""
            if not hmac.compare_digest(supplied,expected):
                self.send_response(401)
                self.send_header("WWW-Authenticate",'Basic realm="Akimbo Studio"')
                self.send_header("Cache-Control","no-store")
                self.end_headers();return False
            return True
        def send(self,data,code=200,ctype="application/json",nonce=None):
            if isinstance(data,dict): data=json.dumps(data)
            body=data.encode()
            self.send_response(code)
            self.send_header("Content-Type",ctype)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("X-Frame-Options","DENY")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; connect-src 'self'; script-src "+("'nonce-"+nonce+"'" if nonce else "'none'")+"; style-src 'nonce-"+(nonce or "none")+"'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)
        def do_GET(self):
            if not self.auth():return
            if self.path=="/api/state":
                data=state.view()
                t=systemctl("show","akimbo-delivery.timer","--property=NextElapseUSecRealtime","--value")
                data["timer"]=t.stdout.strip()[:160] if t and t.returncode==0 else "Not configured/observed"
                self.send(data)
            elif self.path=="/":
                nonce=secrets.token_urlsafe(24)
                html=f"""<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><meta name=csrf content="{csrf}"><title>Akimbo Engineering Studio</title><style nonce="{nonce}">{STYLE}</style></head><body><main><header><div><h1>Akimbo Engineering Studio</h1><p>One project at a time · Linux control room</p></div><div><button id=refresh>Refresh</button> <button class=primary id=start>Start workflow manually</button> <button id=pause>Pause studio</button></div></header><p id=message role=status></p><section><div id=status>Loading</div><p id=task></p><small id=heartbeat></small><p id=schedule></p><button id=recover hidden>Recover stopped run</button></section><section><h2>Project portfolio</h2><div id=project-list></div></section><section><h2>Activity log</h2><div id=event-list></div></section></main><script nonce="{nonce}">{SCRIPT}</script></body></html>"""
                self.send(html,ctype="text/html; charset=utf-8",nonce=nonce)
            else:self.send({"message":"Not found"},404)
        def do_POST(self):
            if not self.auth():return
            if self.headers.get("Origin") not in origins or not hmac.compare_digest(self.headers.get("X-Studio-CSRF",""),csrf):
                self.send({"message":"Request origin or CSRF token denied."},403);return
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Type")!="application/json" or self.headers.get("Content-Length")!="2":
                self.send({"message":"Invalid request."},400);return
            if self.rfile.read(2)!=b"{}":
                self.send({"message":"Invalid request."},400);return
            try:
                if self.path=="/api/run":
                    if state.setting("paused",False) or state.setting("run",{}).get("status")=="running":
                        raise Blocked("Paused or previous run remains unclosed.")
                    result=systemctl("start","--no-block","akimbo-manual.service")
                    if not result or result.returncode!=0:raise Blocked("Manual systemd service not available.")
                    self.send({"message":"Manual run requested. Runner must acquire the process lock."})
                elif self.path in {"/api/pause","/api/resume"}:
                    paused=self.path.endswith("pause")
                    state.set("paused",paused);state.event("Owner","status","Studio paused." if paused else "Studio resumed.")
                    self.send({"message":"Paused; runner stops at next checkpoint." if paused else "Resumed."})
                elif self.path=="/api/recover":
                    state.recover();self.send({"message":"Previous run lock recovered."})
                else:self.send({"message":"Not found"},404)
            except Blocked as e:self.send({"message":str(e)},409)
    with ThreadingHTTPServer(("127.0.0.1",port),Handler) as server:
        server.serve_forever()
