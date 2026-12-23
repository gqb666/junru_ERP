import os
from contextlib import contextmanager
from threading import RLock
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker
from . import config
from .models import Base, Workspace, User

def use_mysql():
    return not os.getenv("JUNRU_SQLITE") and (config.HOME/"database.protected").exists()

def connect_mysql():
    import pymysql
    from .db_transport import tls_options
    cfg=config.mysql_config()
    # Linux deployment has a dedicated MySQL server with networking disabled.
    if os.getenv("JUNRU_CLOUD_SITE")=="1" and os.name=="posix" and cfg.get("unix_socket")=="/srv/mysql/mysqld.sock":
        return pymysql.connect(unix_socket=cfg["unix_socket"],user=cfg["user"],password=cfg["password"],
            database=cfg["database"],connect_timeout=8,read_timeout=22,write_timeout=15,local_infile=False,
            charset="utf8mb4",autocommit=False,init_command="SET time_zone = '+00:00'")
    os.environ["JR_DB_SHA256"]=cfg.pop("fingerprint")
    opts=tls_options(cfg["host"], require_tls=True)
    conn=pymysql.connect(**cfg,**opts,connect_timeout=9,read_timeout=24,write_timeout=12,local_infile=False,
        charset="utf8mb4",autocommit=False,defer_connect=True,init_command="SET time_zone = '+00:00'")
    if not getattr(conn,"_ssl_required",False):
        raise RuntimeError("MySQL 驱动必须支持强制加密连接。")
    conn.connect()
    return conn

def make_engine():
    if use_mysql():
        return create_engine("mysql+pymysql://",creator=connect_mysql,
            pool_recycle=300,pool_size=5,max_overflow=4,pool_timeout=12,pool_pre_ping=True,
            pool_use_lifo=True,hide_parameters=True)
    if not os.getenv("JUNRU_SQLITE"):
        raise RuntimeError("没有本机 MySQL 配置。独立演示可显式设置 JUNRU_SQLITE=sample。")
    db=config.HOME/"sample.sqlite3"
    engine=create_engine(f"sqlite:///{db.as_posix()}",connect_args={"check_same_thread":False,"timeout":20},hide_parameters=True)
    @event.listens_for(engine,"connect")
    def _init(c, *_):
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA journal_mode=WAL")
    return engine

engine=make_engine()
Session=sessionmaker(engine,expire_on_commit=False,autoflush=False)
_write_lock=RLock()

@contextmanager
def write():
    with _write_lock,Session.begin() as s:
        ws=s.scalar(select(Workspace).where(Workspace.id=="main").with_for_update())
        if ws is None:raise RuntimeError("工作区尚未初始化")
        yield s,ws
        ws.revision+=1

def external_reader():
    """A query-only session whose connection can be released before external I/O."""
    return Session(info={"external_reader":True})

def release_reader(u):
    from sqlalchemy.orm import object_session
    s=object_session(u)
    if s is None or not s.info.get("external_reader") or not s.in_transaction():return
    if s.new or s.deleted or s.dirty:raise RuntimeError("外部查询不能提交业务更改")
    s.commit()  # expire_on_commit=False keeps the authorized projection in memory.

@event.listens_for(User,"after_insert")
def _assign_personal_root(mapper,connection,user):
    from .workspace_files import provision
    provision(connection,user.id)


def init():
    if not use_mysql():
        Base.metadata.create_all(engine)
    from .seed import initialize
    with Session.begin() as s:
        if not s.get(Workspace,"main"):
            initialize(s)
        from .workspace_files import backfill
        backfill(s)