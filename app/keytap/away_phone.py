"""Optional, temporary approval page for one personal Tailscale phone."""
import http.server
import ipaddress
import json
import os
from pathlib import Path
import queue
import secrets
import subprocess
import threading

_PAGE = b"""<!doctype html><html lang="en"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Keytap approvals</title><style>
body{font:16px/1.55 system-ui;background:#fff4f7;color:#332433;margin:7vh auto;padding:22px;max-width:410px}
h1{font:34px Georgia}h3{color:#aa184b}main{padding:22px;background:white;border-radius:22px}
button{width:100%;border-radius:16px;border:0;background:#ffd1dc;color:#8c113b;margin:6px 0;padding:15px;font:bold 16px system-ui}
#yes{background:#c2255c;color:white}pre{font:inherit;white-space:pre-wrap;overflow-wrap:anywhere}
</style><h3>Keytap / Away Mode</h3><h1>Review access</h1>
<main><pre id="detail">Connecting...</pre><section hidden id="actions">
<p>Website labels can be misleading. Only approve an action you expected.</p>
<button id="yes">Allow once</button><button id="no">Deny</button></section></main>
<button id="stop" hidden>Stop Away Mode</button>
<script>
const secret=location.hash.slice(1), $=s=>document.getElementById(s)
let current='',busy=false
async function call(choice='status'){
 if(busy)return
 busy=true
 try{
 const r=await fetch('/',{method:'POST',headers:{Authorization:'Bearer '+secret,'Content-Type':'application/json'},
 body:JSON.stringify({choice,id:current}),signal:AbortSignal.timeout(5000)})
 if(!r.ok)throw Error()
 const data=await r.json()
 current=data.id||''
 $('detail').textContent=data.text
 $('actions').hidden=!current
 $('stop').hidden=data.stopped
 }catch(e){current='';$('actions').hidden=true;$('detail').textContent='Disconnected. Check Keytap on your PC.'}
 finally{busy=false}
}
$('yes').onclick=()=>call('allow');$('no').onclick=()=>call('deny');$('stop').onclick=()=>call('stop')
call();setInterval(()=>{if(!document.hidden)call()},2500)
</script></html>"""


def personal_phone():
    cli = Path(os.environ.get('ProgramW6432') or os.environ['ProgramFiles']) / 'Tailscale' / 'tailscale.exe'
    state = json.loads(subprocess.check_output([str(cli), 'status', '--json'], timeout=6,
                       stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW))
    me = state['Self']
    phones = [p for p in state['Peer'].values() if p.get('UserID') == me.get('UserID')
              and p.get('Online') and not p.get('Tags') and not p.get('Expired')
              and str(p.get('OS', '')).lower() in ('android', 'ios')]
    if not me.get('UserID') or not me.get('Online') or len(phones) != 1:
        raise ValueError('Connect exactly one personal phone to Tailscale.')

    def address(peer):
        return next(ip for ip in peer['TailscaleIPs'] if ipaddress.ip_address(ip) in
                    ipaddress.ip_network('100.64.0.0/10'))
    return address(me), address(phones[0])


class Phone:
    def __init__(self, local, remote):
        self.events = queue.Queue(maxsize=8)
        self.snapshot = {'text': 'Waiting for a request.'}
        secret = secrets.token_urlsafe(32)
        phone = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def setup(self):
                self.request.settimeout(3)
                super().setup()

            def reply(self, code, body=b'', kind='application/json'):
                self.send_response(code)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Referrer-Policy', 'no-referrer')
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Security-Policy', "default-src 'none'; connect-src 'self'; "
                                 "style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(body)

            def allowed(self):
                return (self.client_address[0] == remote and self.path == '/'
                        and self.headers.get('Host') == phone.host)

            def do_GET(self):
                if not self.allowed():
                    return self.reply(404)
                self.reply(200, _PAGE, 'text/html; charset=utf-8')

            def do_POST(self):
                if (not self.allowed() or self.headers.get('Origin') != 'http://' + phone.host
                        or not secrets.compare_digest(self.headers.get('Authorization', '').encode(),
                                                      ('Bearer ' + secret).encode())):
                    return self.reply(403)
                try:
                    length = int(self.headers.get('Content-Length', 0))
                    if not 0 < length < 500:
                        return self.reply(400)
                    data = json.loads(self.rfile.read(length))
                    action, ref = data['choice'], data['id']
                    if action == 'status':
                        return self.reply(200, json.dumps(phone.snapshot).encode())
                    if action not in ('allow', 'deny', 'stop'):
                        return self.reply(400)
                    if action != 'stop' and (not ref or ref != phone.snapshot.get('id')):
                        return self.reply(409)
                    phone.events.put_nowait((action, ref))
                    self.reply(202, json.dumps({'text': 'Request queued.', 'stopped': action == 'stop'}).encode())
                except (ValueError, KeyError, TypeError, queue.Full):
                    self.reply(400)

        self.server = http.server.ThreadingHTTPServer((local, 0), Handler)
        self.host = f'{local}:{self.server.server_port}'
        self.url = f'http://{self.host}/#{secret}'
        threading.Thread(target=self.server.serve_forever, args=(.1,), daemon=True).start()

    def close(self):
        self.snapshot = {}
        self.server.shutdown()
        self.server.server_close()
