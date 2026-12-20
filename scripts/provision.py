"""Attach *only* new application tables in the explicitly selected V1.3 test database."""
import getpass,json,os,sys,re,secrets,warnings,ipaddress
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pymysql
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable,CreateIndex
from backend.models import Base
from backend.config import HOME,ROOT,read_secret,write_private
from backend.db_transport import tls_options

def ddl():
    dialect=mysql.dialect()
    for table in Base.metadata.sorted_tables:
        if not re.fullmatch(r'jr2_[a-z_]+',table.name):raise RuntimeError("Unexpected name")
        yield str(CreateTable(table).compile(dialect=dialect)).strip()+' ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin'
        for ix in sorted(table.indexes,key=lambda x:x.name):
            yield str(CreateIndex(ix).compile(dialect=dialect)).strip()

def main():
    if sys.argv[1:]==["--ddl"]:
        statements=list(ddl())
        (ROOT/"docs"/"schema.sql").write_text(";\n\n".join(statements)+";\n",encoding="utf8")
        print("DDL",len(Base.metadata.tables))
        return
    if len(sys.argv)!=3 or sys.argv[1]!="--attach-trial" or not sys.stdin.isatty():
        raise SystemExit("Only interactive --attach-trial <exact-trial-name> supported.")
    trial=read_secret(HOME.parent/'McpTrial'/'trial-v13.dpapi')
    name=trial["JR_DB_NAME"]
    if not re.fullmatch("jr_agent_test_[a-f0-9]{12}", name) or name!=sys.argv[2]:
        raise SystemExit("Target not authorized.")
    profile=HOME/"database.protected"
    if profile.exists():raise SystemExit("Already configured.")
    os.environ["JR_DB_SHA256"]=trial['JR_DB_SHA256']
    host=trial["JR_DB_HOST"]
    cfg=dict(database=name,user="jrw_"+secrets.token_hex(6),password=secrets.token_urlsafe(34)+"2B!",
        host=host,port=int(trial["JR_DB_PORT"]),fingerprint=trial['JR_DB_SHA256'])
    warnings.simplefilter('error',getpass.GetPassWarning)
    pw=getpass.getpass('ready ')
    con=pymysql.connect(user="root",password=pw,host=host,port=cfg['port'],database=name,
         **tls_options(host,require_tls=True),charset="utf8mb4",connect_timeout=10,read_timeout=32,write_timeout=16,
         defer_connect=True,autocommit=True)
    if not getattr(con,"_ssl_required",False):raise RuntimeError("TLS required")
    con.connect()
    with con,con.cursor() as q:
        q.execute("SELECT DATABASE(), SUBSTRING_INDEX(USER(),'@',-1)")
        current,peer=q.fetchone()
        if name!=current:raise RuntimeError("Target changed")
        peer=str(ipaddress.ip_address(peer)) if peer!="localhost" else peer
        q.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
        if not q.fetchone()[1]:raise RuntimeError("TLS required")
        q.execute("SELECT TABLE_NAME FROM information_schema.tables WHERE TABLE_SCHEMA=DATABASE() AND LEFT(TABLE_NAME,4)='jr2_'")
        if q.fetchall():raise RuntimeError("Existing jr2_ tables detected. No changes.")
        for sql in ddl():
            q.execute(sql)
        print("Tables created",len(Base.metadata.tables),flush=True)
        write_private(HOME/"setup.pending",json.dumps(cfg).encode())
        q.execute("CREATE USER %s@%s IDENTIFIED BY %s REQUIRE SSL WITH MAX_USER_CONNECTIONS 15",
                  (cfg["user"],peer,cfg["password"]))
        for table in Base.metadata.sorted_tables:
            priv="SELECT,INSERT" if table.name in ['jr2_audit','jr2_requests','jr2_follow','jr2_allocations','jr2_adjustments'] else "SELECT,INSERT,UPDATE"
            if table.name=='jr2_lines':priv+=",DELETE"
            q.execute("GRANT "+priv+" ON "+name+"."+table.name+" TO %s@%s",(cfg["user"],peer))
        os.replace(HOME/"setup.pending",profile)
    print("Ready. Restricted account and TLS, original schema unchanged.")
if __name__=="__main__":
    try:main()
    except pymysql.MySQLError as e:
        print("MySQL error number",e.args[0]if type(e.args[0])==int else "unknown")
        raise SystemExit(1)
