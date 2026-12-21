"""Provision the optional high-port HTTPS entrance. Certificates stay outside the repository."""
from pathlib import Path
from urllib.parse import urlsplit
import argparse,ipaddress,json,secrets,os,subprocess,re,ssl,tempfile
ROOT=Path.home()/"junru-worker"
BASE=ROOT/"public-edge"
PROFILE=ROOT/"site"/"state"/"public-edge.json"
SOCKET_DIR=ROOT/"site"/"ingress"
SCRIPT=Path(__file__).resolve().parent
NAME="junru-trial-https"
def atomic(path,raw):
    with tempfile.NamedTemporaryFile(mode="w",dir=path.parent,encoding="utf8",delete=False) as f:
        f.write(raw)
    os.replace(f.name,path)
def validate_domain(domain):
    name=(domain or "").lower()
    if (len(name)>253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",name)):
        raise SystemExit("Enter the DNS name covered by the public certificate")
    return name

def install_chain(domain):
    live=BASE/"config"/"live"/"junru-public"
    dest=BASE/"certs"
    for filename in ("domain.pem","domain.key"):
        if (dest/filename).is_symlink():raise SystemExit("Unexpected certificate path")
    subprocess.run(["openssl","verify","-purpose","sslserver","-verify_hostname",domain,
        "-untrusted",str(live/"chain.pem"),str(live/"cert.pem")],check=True)
    subprocess.run(["openssl","x509","-checkend","86400","-in",str(live/"cert.pem"),"-noout"],check=True)
    chain=(live/"fullchain.pem").read_text("ascii")
    if not chain.startswith((live/"cert.pem").read_text("ascii").strip()):raise SystemExit("Invalid fullchain order")
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(live/"fullchain.pem",live/"privkey.pem")
    atomic(dest/"domain.pem",chain)
    atomic(dest/"domain.key",(live/"privkey.pem").read_text("ascii"))
    (dest/"domain.key").chmod(0o400)

def prepare(ip,port,domain):
    domain=validate_domain(domain)
    addr=ipaddress.IPv4Address(ip)
    if not addr.is_global or not (1024<=port<=65535) or port==17321:
        raise SystemExit("A public IPv4 address and a dedicated high port are required")
    origin=f"https://{domain}:{port}"
    previous=f"https://{addr}:{port}"
    data=json.loads(PROFILE.read_text()) if PROFILE.exists() else dict(origin=origin,key=secrets.token_hex(32))
    if data.get("origin") not in (origin,previous) or not re.fullmatch("[a-f0-9]{64}",data.get("key","")):raise SystemExit("Unexpected active profile")
    tls=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(BASE/"certs"/"tls.pem",BASE/"certs"/"tls.key")
    data["origin"]=origin
    raw=(SCRIPT/"public.nginx.in").read_text(encoding="utf8")
    rendered=raw.replace("__IP__",str(addr)).replace("__HOST__",domain).replace("__PORT__",str(port)).replace("__EDGE__",data["key"])
    out=BASE/"proxy"/"nginx.conf"
    if out.is_symlink() or PROFILE.is_symlink():raise SystemExit("Unexpected profile path")
    if SOCKET_DIR.is_symlink():raise SystemExit("Unexpected gateway directory")
    SOCKET_DIR.mkdir(mode=0o700,exist_ok=True)
    install_chain(domain)
    atomic(out,rendered)
    test=["docker","run","--rm","--network=none",*flags(),"nginx:latest","-t","-c","/proxy/nginx.conf"]
    subprocess.run(test,check=True)
    atomic(PROFILE,json.dumps(data))
    print("Prepared",origin)
def flags():
    return ["--pull=never","--read-only","--user","1000:1000","--cap-drop=ALL","-v",str(SOCKET_DIR)+":/ingress:ro",
        "--security-opt","no-new-privileges","--tmpfs=/tmp:rw,noexec,nosuid,nodev,size=96m,mode=1777",
        "--pids-limit=32","--memory=220m","--log-opt=max-size=3m","--log-opt=max-file=2",
        "-v",str(BASE/"certs")+":/certs:ro","-v",str(BASE/"proxy")+":/proxy:ro","--entrypoint","nginx"]
def start():
    if not PROFILE.is_file() or not (BASE/"proxy"/"nginx.conf").is_file():raise SystemExit("Run prepare before start")
    port=urlsplit(json.loads(PROFILE.read_text())["origin"]).port
    if not port or not 1024<=port<=65535 or port==17321:raise SystemExit("Unexpected port")
    if not (SOCKET_DIR/"web.sock").is_socket():raise SystemExit("Application ingress is not ready")
    existing=subprocess.run(["docker","inspect","--format",'{{index .Config.Labels "junru.workspace"}}',NAME],capture_output=True,text=True)
    if existing.returncode==0:
        if existing.stdout.strip()!="public-gateway":raise SystemExit("Name already in use")
        network=subprocess.check_output(["docker","inspect","--format","{{.HostConfig.NetworkMode}}",NAME],text=True)
        if network.strip()!="bridge":raise SystemExit("Migrate the existing gateway to bridge mode before reloading")
        running=subprocess.check_output(["docker","inspect","--format","{{.State.Running}}",NAME],text=True)
        if running.strip()!="true":subprocess.run(["docker","start",NAME],check=True)
        subprocess.run(["docker","exec",NAME,"nginx","-t","-c","/proxy/nginx.conf"],check=True)
        subprocess.run(["docker","kill","--signal=HUP",NAME],check=True)
    else:
        subprocess.run(["docker","run","-d","--name",NAME,"--label","junru.workspace=public-gateway","--restart=unless-stopped",
            "--network=bridge","--publish",f"0.0.0.0:{port}:{port}/tcp",*flags(),"nginx:latest","-g","daemon off;","-c","/proxy/nginx.conf"],check=True)
    print("Public HTTPS gateway online")
if __name__=="__main__":
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["prepare","start"])
    p.add_argument("--domain")
    p.add_argument("--ip");p.add_argument("--port",type=int,default=17443)
    args=p.parse_args()
    if args.action=="prepare":prepare(args.ip,args.port,args.domain)
    else:start()
