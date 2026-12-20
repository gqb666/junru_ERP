"""Double-click launcher. Does not pass a password or database address to the browser."""
from pathlib import Path
import os,sys,subprocess,time,argparse,hmac,secrets,webbrowser,json
from urllib.request import Request,build_opener,ProxyHandler,HTTPRedirectHandler

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.chdir(ROOT)
from backend import config
from backend.auth import issue_ticket
URL='http://127.0.0.1:'+str(config.WEB_PORT)
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):return None

def check():
    nonce=secrets.token_hex(16)
    try:
        with build_opener(ProxyHandler({}),NoRedirect()).open(URL+'/api/health?challenge='+nonce,timeout=3) as r:
            data=json.loads(r.read(4096))
    except OSError:return None
    except Exception:raise SystemExit('该端口被其他程序占用，请先关闭冲突程序。') from None
    if not isinstance(data,dict) or data.get('app')!='junru-workspace' or not hmac.compare_digest(data.get('proof',''),config.sign('service',nonce)):
        raise SystemExit('无法验证本机工作区身份，未提交登录凭证。')
    expected='sqlite-sample' if os.getenv('JUNRU_SQLITE') else 'mysql-test'
    if data.get('storage')!=expected:raise SystemExit('当前端口指向不同工作区。')
    return data

def stop():
    if not check():return
    body=str(int(time.time()))+'.'+secrets.token_hex(16)
    req=Request(URL+'/api/local/stop',data=json.dumps({'ticket':body+'.'+config.sign('stop',body)}).encode(),
        headers={'Content-Type':'application/json','X-Junru':'workspace'})
    with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=5):pass
    for i in range(100):
        time.sleep(.2)
        if not check():
            print('本机君如协同服务已停止。');return
    raise SystemExit('服务仍在完成操作，稍后再试。')

def ensure():
    ready=check()
    if ready:return ready
    if not (ROOT/'web/dist/index.html').is_file():raise SystemExit('页面尚未构建，请先运行 npm run build。')
    if not os.getenv('JUNRU_SQLITE') and not (config.HOME/'database.protected').exists():
        raise SystemExit('本机未配置测试库。请按照 README 部署，不会自动切换数据。')
    log=config.HOME/'service.log'
    print('正在连接君如协同…',flush=True)
    options={'creationflags':subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP} if os.name=='nt' else {'start_new_session':True}
    with log.open('ab')as f:
        proc=subprocess.Popen([sys.executable,'-B','-m','backend.app'],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=f,stderr=f,
            env={**os.environ,'PYTHONUTF8':'1'},close_fds=True,**options)
    start=time.monotonic()
    while time.monotonic()-start<52:
        time.sleep(.3)
        info=check()
        if info:return info
        if proc.poll() is not None:break
    raise SystemExit('启动失败。请检查与测试库的连接。错误记录在 '+str(log))

def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--stop',action='store_true')
    cli.add_argument('--no-browser',action='store_true')
    cli.add_argument('--restart',action='store_true')
    cli.add_argument('--chat',action='store_true',help='直接进入业务聊天')
    cli.add_argument('--deals',action='store_true',help='直接进入成交表')
    cli.add_argument('--models',action='store_true',help='打开最新的模型服务配置面板')
    args=cli.parse_args()
    if args.stop or args.restart:stop()
    if args.stop:return
    info=ensure()
    print('君如协同 '+URL+' · '+info['storage']+' · v'+info['version'],flush=True)
    if not args.no_browser:
        query='?setup=provider&v='+info['version'] if args.models else ''
        if args.chat:query='?v='+info['version']
        dest=URL+'/'+query+'#launch='+issue_ticket()+('&page=chat' if args.chat else '&page=deals' if args.deals else '')
        if os.name=='nt':os.startfile(dest)
        else:webbrowser.open(dest)

if __name__=='__main__':main()