"""Local browser GUI. No web framework or GUI toolkit is required."""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
import webbrowser

from mtslinker.cli import extract_ids_from_url
from mtslinker.runtime import check_environment, system_report


class Job:
    def __init__(self):
        self.lock = threading.RLock()
        self.process = None
        self.active = False
        self.cancelled = False
        self.lines = deque(maxlen=150)
        self.phase = 'idle'
        self.percent = 0
        self.result = None
        self.output = str(Path.home() / 'Downloads')

    def snapshot(self):
        with self.lock:
            return {'active': self.active, 'phase': self.phase, 'percent': self.percent,
                    'result': self.result, 'logs': list(self.lines), 'output': self.output}

    def start(self, data):
        url = str(data.get('url', '')).strip()
        profile = data.get('profile', 'auto')
        if not extract_ids_from_url(url)[0]:
            raise ValueError('Нужна ссылка MTS Link с record-new.')
        if profile not in ('auto', 'low', 'balanced', 'normal'):
            raise ValueError('Неизвестный режим.')
        output = Path(str(data.get('output', self.output))).expanduser().resolve()
        output.mkdir(parents=True, exist_ok=True)
        errors = check_environment()
        if errors:
            raise ValueError('\n'.join(errors))
        with self.lock:
            if self.active:
                raise ValueError('Загрузка уже запущена.')
            self.output = str(output)
            self.lines.clear(); self.phase = 'starting'; self.percent = 0
            self.result = None; self.cancelled = False
            command = [sys.executable, '-u', '-m', 'mtslinker.cli', url,
                       '--profile', profile, '--output-dir', str(output)]
            if data.get('multitrack'):
                command.append('--multitrack')
            env = dict(os.environ, MTSLINKER_JSON_EVENTS='1', PYTHONIOENCODING='utf-8')
            # Keep session credentials out of argv and out of the GUI log.
            env['MTSLINKER_SESSION_ID'] = str(data.get('session', ''))
            options = {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {'start_new_session': True}
            self.process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                            text=True, encoding='utf-8', errors='replace', env=env, **options)
            self.active = True
            threading.Thread(target=self.read, args=(self.process, env['MTSLINKER_SESSION_ID']), daemon=True).start()

    def read(self, process, secret):
        try:
            for line in process.stdout:
                line = line.strip()
                if not line:
                    continue
                with self.lock:
                    if line.startswith('MTSLINKER_EVENT '):
                        try:
                            event = json.loads(line[len('MTSLINKER_EVENT '):])
                            self.phase, self.percent = event['phase'], event['percent']
                        except (ValueError, KeyError):
                            pass
                    elif 'Rendering:' not in line and not line.startswith('Downloading '):
                        self.lines.append(line.replace(secret, '***') if secret else line)
            code = process.wait()
            with self.lock:
                self.active = False
                self.result = 'cancelled' if self.cancelled else ('success' if code == 0 else 'error')
                self.phase = self.result
                if self.result == 'success':
                    self.percent = 100
        finally:
            process.stdout.close()

    def stop(self):
        with self.lock:
            process = self.process
            if not self.active or process is None or process.poll() is not None:
                return
            self.cancelled = True
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        else:
            try:
                os.killpg(process.pid, signal.SIGINT)
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try: os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError: pass
            except ProcessLookupError:
                pass


PAGE = r'''<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>MTSLinker</title><style>
*{box-sizing:border-box}body{margin:0;background:#f2f4f8;color:#182132;font:16px system-ui,sans-serif}
main{max-width:820px;margin:36px auto;padding:28px;background:white;border-radius:20px;box-shadow:0 10px 40px #18213212}
h1{margin:0 0 8px}p{color:#576275;line-height:1.5}label{display:block;font-weight:600;margin:18px 0 6px}
input:not([type=checkbox]),select{width:100%;padding:12px;border:1px solid #c9d0dc;border-radius:9px;font:inherit}
.row{display:flex;gap:12px;align-items:center}.row>input{flex:1;min-width:0}button{border:0;border-radius:9px;padding:12px 18px;font:inherit;cursor:pointer;background:#e8ecf3;color:#182132}
button.primary{background:#3859e8;color:white}button:disabled{opacity:.45;cursor:default}.actions{display:flex;gap:10px;margin:24px 0}
progress{width:100%;height:18px;accent-color:#3859e8}pre{background:#141c2c;color:#e3e9f4;padding:16px;border-radius:10px;height:210px;overflow:auto;white-space:pre-wrap;font-size:12px}
#system{padding:14px;background:#f2f4f8;border-radius:10px;font-size:14px}#message{white-space:pre-wrap;color:#b22737}
dialog{border:1px solid #ccd3de;border-radius:12px;max-width:650px;width:90%}#folders{display:flex;flex-direction:column;gap:6px;max-height:300px;overflow:auto}#folders button{text-align:left}
@media(max-width:600px){main{margin:0;border-radius:0;padding:20px}.actions{flex-wrap:wrap}}
</style><main><h1>MTSLinker</h1><p>Скачивание записей MTS Link с автоматической настройкой под компьютер.</p>
<div id="system">Проверяем систему…</div>
<label for="url">Ссылка на запись</label><input id="url" type="url" placeholder="https://my.mts-link.ru/…/record-new/…">
<label for="session">Session ID · для закрытых записей</label><input id="session" type="password" autocomplete="off" placeholder="Не сохраняется между запусками">
<label for="output">Папка сохранения</label><div class="row"><input id="output"><button id="browse">Выбрать</button></div>
<label for="profile">Режим работы</label><select id="profile"><option value="auto">Автоматически</option><option value="low">Экономный · до 720p</option><option value="balanced">Сбалансированный</option><option value="normal">Обычный</option></select>
<label><input id="multitrack" type="checkbox"> Отдельные аудиодорожки спикеров</label>
<div class="actions"><button class="primary" id="start">Скачать</button><button id="stop" disabled>Остановить</button><button id="open">Открыть папку</button></div>
<div id="message" role="alert"></div><p id="status" aria-live="polite">Готов к запуску</p><progress id="progress" max="100" value="0"></progress>
<details><summary>Подробный лог</summary><pre id="log"></pre></details>
<dialog id="picker"><h3>Папка сохранения</h3><p id="folderpath"></p><div id="folders"></div><div class="actions"><button id="choose" class="primary">Сохранить сюда</button><button id="closepicker">Отмена</button></div></dialog>
</main><script>
const token=location.hash.slice(1), el=id=>document.getElementById(id);let folder='',initialized=false;
async function api(path,data){const r=await fetch(path,{method:data?'POST':'GET',headers:{'X-MTSLinker-Token':token,'Content-Type':'application/json'},body:data?JSON.stringify(data):undefined});const v=await r.json();if(!r.ok)throw Error(v.error||'Ошибка сервера');return v;}
async function safely(fn){try{el('message').textContent='';await fn()}catch(e){el('message').textContent=e.message}}
el('start').onclick=()=>safely(()=>api('/start',{url:el('url').value,session:el('session').value,output:el('output').value,profile:el('profile').value,multitrack:el('multitrack').checked}));
el('stop').onclick=()=>safely(()=>api('/stop',{}));el('open').onclick=()=>safely(()=>api('/open',{path:el('output').value}));
async function folders(path){const v=await api('/folders?path='+encodeURIComponent(path));folder=v.path;el('folderpath').textContent=folder;el('folders').replaceChildren();for(const d of [{name:'↑ На уровень выше',path:v.parent},...v.children]){const b=document.createElement('button');b.textContent=d.name;b.onclick=()=>safely(()=>folders(d.path));el('folders').append(b)}}
el('browse').onclick=()=>safely(async()=>{await folders(el('output').value);el('picker').showModal()});el('choose').onclick=()=>{el('output').value=folder;el('picker').close()};el('closepicker').onclick=()=>el('picker').close();
const phases={idle:'Готов к запуску',starting:'Подготовка',download:'Скачивание',render:'Сборка видео',success:'Готово',error:'Ошибка — подробности в логе',cancelled:'Остановлено'};
async function poll(){try{const v=await api('/status');if(!initialized){el('output').value=v.output;el('system').textContent=`${v.system.os} · ${v.system.arch} · CPU: ${v.system.cpu} · RAM: ${v.system.ram_gib??'?'} ГБ · Авторежим: ${v.system.recommended}`;initialized=true;if(v.errors.length)el('message').textContent=v.errors.join('\n')}
el('start').disabled=v.active||v.errors.length>0;el('stop').disabled=!v.active;el('profile').disabled=v.active;el('progress').value=v.percent;el('status').textContent=phases[v.phase]+(v.phase==='download'||v.phase==='render'?' · '+Math.round(v.percent)+'%':'');el('log').textContent=v.logs.join('\n');}catch(e){el('status').textContent='Нет связи с MTSLinker. Перезапустите GUI.'}setTimeout(poll,750)}poll();
</script></html>'''


def make_server(port=0):
    job = Job()
    token = secrets.token_urlsafe(32)
    report, errors = system_report(), check_environment()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass
        def reply(self, value, status=200):
            raw = json.dumps(value, ensure_ascii=False).encode('utf-8')
            self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw))); self.send_header('Cache-Control', 'no-store')
            self.end_headers(); self.wfile.write(raw)
        def allowed(self):
            return secrets.compare_digest(self.headers.get('X-MTSLinker-Token',''), token)
        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path == '/':
                raw=PAGE.encode('utf-8'); self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(raw)))
                self.send_header('X-Frame-Options','DENY'); self.end_headers(); self.wfile.write(raw); return
            if not self.allowed(): self.reply({'error':'Access denied'},403); return
            if parsed.path == '/status': self.reply({**job.snapshot(),'system':report,'errors':errors}); return
            if parsed.path == '/folders':
                try:
                    path=Path(parse_qs(parsed.query).get('path',[job.output])[0]).expanduser().resolve()
                    children=sorted(({'name':p.name,'path':str(p)} for p in path.iterdir() if p.is_dir()),key=lambda p:p['name'].lower())
                    self.reply({'path':str(path),'parent':str(path.parent),'children':children})
                except OSError as error: self.reply({'error':str(error)},400)
                return
            self.reply({'error':'Not found'},404)
        def do_POST(self):
            if not self.allowed(): self.reply({'error':'Access denied'},403); return
            try:
                length=int(self.headers.get('Content-Length',0))
                if not 0 < length <= 16384: raise ValueError('Invalid request size')
                data=json.loads(self.rfile.read(length))
                if self.path == '/start': job.start(data)
                elif self.path == '/stop': job.stop()
                elif self.path == '/open':
                    path=str(Path(data.get('path',job.output)).expanduser().resolve())
                    if not os.path.isdir(path): raise ValueError('Папка не существует.')
                    if os.name=='nt': os.startfile(path)
                    else: subprocess.Popen(['open' if sys.platform=='darwin' else 'xdg-open',path])
                else: self.reply({'error':'Not found'},404); return
                self.reply({'ok':True})
            except (OSError, ValueError, TypeError) as error: self.reply({'error':str(error)},400)

    server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
    return server, job, token


def main(argv=None):
    parser=argparse.ArgumentParser(description='MTSLinker local browser GUI')
    parser.add_argument('--no-browser',action='store_true')
    parser.add_argument('--port',type=int,default=0)
    args=parser.parse_args(argv)
    server,job,token=make_server(args.port)
    url=f'http://127.0.0.1:{server.server_port}/#{token}'
    print('MTSLinker GUI: '+url,flush=True)
    if not args.no_browser: webbrowser.open(url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally: job.stop(); server.server_close()


if __name__=='__main__': main()
