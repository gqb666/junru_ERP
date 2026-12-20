"""Bootstrap an isolated, private, socket-only MySQL trial. Run in the provisioning container."""
import json
import os
from pathlib import Path
import secrets
import time
import pymysql
from backend import config
from backend.models import Base
from scripts.provision import ddl

def main():
    if os.environ.get("JUNRU_CLOUD_SITE")!="1" or not config.TRIAL:raise RuntimeError("Trial only")
    sock="/srv/mysql/mysqld.sock"
    path=config.HOME/"database.protected"
    pending=config.HOME/"database.pending"
    root_secret=Path("/run/provision").read_text().strip()
    if path.exists():
        profile=config.mysql_config()
    elif pending.exists():profile=config.read_secret(pending)
    else:
        profile=dict(database="jr_agent_test_cloud",user="jrw_site",unix_socket=sock,
                     password=secrets.token_urlsafe(36)+"X1!")
        config.write_private(pending,config.serialize(profile).encode())
    assert profile["database"]=="jr_agent_test_cloud" and profile["user"]=="jrw_site"
    for attempt in range(60):
        try:
            conn=pymysql.connect(unix_socket=sock,user="root",password=root_secret,local_infile=False,
                                 charset="utf8mb4",autocommit=True,connect_timeout=4)
            with conn.cursor() as q:
                q.execute("SELECT @@skip_networking")
                if q.fetchone()[0]!=1:raise RuntimeError("MySQL network is not isolated")
            break
        except pymysql.MySQLError:
            if attempt==59:raise RuntimeError("Private database not ready") from None
            time.sleep(1)
    with conn,conn.cursor() as q:
        q.execute("CREATE DATABASE IF NOT EXISTS jr_agent_test_cloud DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
        q.execute("USE jr_agent_test_cloud")
        for stmt in ddl():
            try:q.execute(stmt)
            except pymysql.MySQLError as exc:
                if exc.args[0] not in (1050,1061):raise
        q.execute("CREATE USER IF NOT EXISTS 'jrw_site'@'localhost' IDENTIFIED BY %s WITH MAX_USER_CONNECTIONS 15",(profile["password"],))
        for table in Base.metadata.sorted_tables:
            perm="SELECT,INSERT" if table.name in ("jr2_audit","jr2_requests","jr2_follow","jr2_allocations","jr2_adjustments") else "SELECT,INSERT,UPDATE"
            if table.name=="jr2_lines":perm+=",DELETE"
            q.execute("GRANT "+perm+" ON jr_agent_test_cloud."+table.name+" TO 'jrw_site'@'localhost'")
    with pymysql.connect(**profile,charset="utf8mb4",local_infile=False) as c,c.cursor() as q:
        q.execute("SELECT COUNT(*) FROM jr2_workspace")
    if not path.exists():os.replace(pending,path)
    print("Verified isolated trial database and restricted service account",len(Base.metadata.tables))

if __name__=="__main__":main()