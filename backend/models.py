"""One isolated workspace per database profile. Only jr2_ tables belong to this app."""
from __future__ import annotations
from sqlalchemy import JSON, Integer, String, BigInteger, Boolean, ForeignKey, UniqueConstraint, Text, Index, CheckConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from datetime import datetime, timezone
from uuid import uuid4

def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")

def uid():
    return uuid4().hex

class Base(DeclarativeBase):
    pass

def ident():
    return mapped_column(String(48),primary_key=True,default=uid)

def fk(table: str, optional: bool = False):
    return mapped_column(String(48),ForeignKey("jr2_"+table+".id"),nullable=optional,index=True)

class Version:
    version: Mapped[int] = mapped_column(default=1,nullable=False)
    created_at: Mapped[str] = mapped_column(String(40),default=now)

class Workspace(Base):
    __tablename__="jr2_workspace"
    id: Mapped[str]=ident()
    revision: Mapped[int]=mapped_column(BigInteger,default=1)
    options: Mapped[dict]=mapped_column(JSON,default=dict)

class Department(Version,Base):
    __tablename__="jr2_departments"
    id: Mapped[str]=ident()
    name: Mapped[str]=mapped_column(String(64),unique=True)
    enabled: Mapped[bool]=mapped_column(default=True)

class User(Version,Base):
    __tablename__="jr2_users"
    id: Mapped[str]=ident()
    username: Mapped[str]=mapped_column(String(60),unique=True)
    name: Mapped[str]=mapped_column(String(60))
    department_id: Mapped[str]=fk("departments")
    team: Mapped[str]=mapped_column(String(48),default="一组")
    role: Mapped[str]=mapped_column(String(24))
    enabled: Mapped[bool]=mapped_column(default=True)
    pw_hash: Mapped[str|None]=mapped_column(String(255))
    auth_version: Mapped[int]=mapped_column(default=1)
    must_change: Mapped[bool]=mapped_column(default=False)

class Provider(Version, Base):
    __tablename__="jr2_providers"
    id: Mapped[str]=ident()
    name: Mapped[str]=mapped_column(String(80),unique=True)
    base_url: Mapped[str]=mapped_column(String(512))
    key_cipher: Mapped[str]=mapped_column(Text,default="")
    models: Mapped[list]=mapped_column(JSON)
    enabled: Mapped[bool]=mapped_column(default=True)
    vision: Mapped[bool]=mapped_column(default=False)
    verified_at: Mapped[str|None]=mapped_column(String(40))

class Policy(Version,Base):
    __tablename__="jr2_model_rules"
    id: Mapped[str]=ident()
    scope: Mapped[str]=mapped_column(String(16))
    scope_id: Mapped[str]=mapped_column(String(48))
    provider_id: Mapped[str|None]=fk("providers",True)
    model: Mapped[str]=mapped_column(String(160))
    mode: Mapped[str]=mapped_column(String(16))
    quota: Mapped[int]=mapped_column(default=0)
    __table_args__=(UniqueConstraint("scope","scope_id"),)

class Meter(Base):
    __tablename__="jr2_model_usage"
    id: Mapped[str]=ident()
    user_id: Mapped[str]=fk("users")
    date: Mapped[str]=mapped_column(String(10))
    rule_id: Mapped[str]=mapped_column(String(48))
    calls: Mapped[int]=mapped_column(default=0)
    __table_args__=(UniqueConstraint("user_id","date","rule_id"),)

class Customer(Version,Base):
    __tablename__="jr2_customers"
    id: Mapped[str]=ident()
    name: Mapped[str]=mapped_column(String(140),index=True)
    owner_id: Mapped[str]=fk("users")
    team: Mapped[str]=mapped_column(String(48))
    contact: Mapped[str]=mapped_column(String(64),default="")
    phone_enc: Mapped[str]=mapped_column(Text,default="")
    phone_tag: Mapped[str]=mapped_column(String(64),default="",index=True)
    phone_mask: Mapped[str]=mapped_column(String(32),default="")
    source: Mapped[str]=mapped_column(String(64))
    acquired_on: Mapped[str]=mapped_column(String(10))
    stage: Mapped[str]=mapped_column(String(24),default="待接收")
    bucket: Mapped[str]=mapped_column(String(16),default="待评估")
    next_on: Mapped[str|None]=mapped_column(String(10))
    note: Mapped[str]=mapped_column(Text,default="")

class Inquiry(Version,Base):
    __tablename__="jr2_inquiries"
    id: Mapped[str]=ident()
    date: Mapped[str]=mapped_column(String(10),index=True)
    account: Mapped[str]=mapped_column(String(128))
    platform: Mapped[str]=mapped_column(String(64))
    team: Mapped[str]=mapped_column(String(48))
    owner_id: Mapped[str]=fk("users")
    created_by: Mapped[str]=fk("users")
    phone_enc: Mapped[str]=mapped_column(Text,default="")
    phone_tag: Mapped[str]=mapped_column(String(64),default="",index=True)
    phone_mask: Mapped[str]=mapped_column(String(32),default="")
    customer_id: Mapped[str]=fk("customers")
    status: Mapped[str]=mapped_column(String(16))
    first_id: Mapped[str|None]=fk("inquiries",True)
    first_key: Mapped[str|None]=mapped_column(String(64),unique=True)
    assigned: Mapped[str]=mapped_column(String(16),default="待接收")
    origin: Mapped[str]=mapped_column(String(20),default="manual")
    reason: Mapped[str]=mapped_column(String(320),default="")
    __table_args__=(Index("jr2_inquiry_person","platform","account"),)

class Follow(Version,Base):
    __tablename__="jr2_follow"
    id: Mapped[str]=ident()
    customer_id: Mapped[str]=fk("customers")
    actor_id: Mapped[str]=fk("users")
    date: Mapped[str]=mapped_column(String(10))
    content: Mapped[str]=mapped_column(Text)
    stage: Mapped[str]=mapped_column(String(20))

class Budget(Version,Base):
    __tablename__="jr2_budgets"
    id: Mapped[str]=ident()
    month: Mapped[str]=mapped_column(String(7),index=True)
    customer_id: Mapped[str]=fk("customers")
    owner_id: Mapped[str]=fk("users")
    bucket: Mapped[str]=mapped_column(String(16))
    sales: Mapped[int|None]=mapped_column(BigInteger)
    cash: Mapped[int|None]=mapped_column(BigInteger)
    __table_args__=(UniqueConstraint("month","owner_id","customer_id"),)

class Goal(Version,Base):
    __tablename__="jr2_goals"
    id: Mapped[str]=ident()
    month: Mapped[str]=mapped_column(String(7))
    owner_id: Mapped[str]=fk("users")
    target: Mapped[int]=mapped_column(BigInteger)
    __table_args__=(UniqueConstraint("month","owner_id"),)

class Sale(Version,Base):
    __tablename__="jr2_sales"
    id: Mapped[str]=ident()
    number: Mapped[str]=mapped_column(String(100),unique=True)
    customer_id: Mapped[str]=fk("customers")
    signed_on: Mapped[str]=mapped_column(String(10),index=True)
    unit: Mapped[str]=mapped_column(String(140))
    payment_terms: Mapped[str]=mapped_column(String(160),default="")
    owner_id: Mapped[str]=fk("users")
    team: Mapped[str]=mapped_column(String(48))
    channel: Mapped[str]=mapped_column(String(64))
    inquiry_id: Mapped[str|None]=fk("inquiries",True)
    category: Mapped[str]=mapped_column(String(16),default="待核")
    amount: Mapped[int]=mapped_column(BigInteger)
    discount: Mapped[int]=mapped_column(BigInteger,default=0)
    status: Mapped[str]=mapped_column(String(24),default="待审核")
    note: Mapped[str]=mapped_column(Text,default="")
    reviewed_by: Mapped[str|None]=fk("users",True)
    reviewed_at: Mapped[str|None]=mapped_column(String(40))
    review_note: Mapped[str]=mapped_column(String(256),default="")
    origin: Mapped[str]=mapped_column(String(20),default="manual")
    __table_args__=(CheckConstraint("amount>0 AND discount>=0"),)

class Line(Base):
    __tablename__="jr2_lines"
    id: Mapped[str]=ident()
    sale_id: Mapped[str]=fk("sales")
    seq: Mapped[int]
    product: Mapped[str]=mapped_column(String(16))
    gross: Mapped[int]=mapped_column(BigInteger)
    net: Mapped[int]=mapped_column(BigInteger)
    __table_args__=(UniqueConstraint("sale_id","seq"),CheckConstraint("net>=0 AND gross>0"),)

class Payment(Version,Base):
    __tablename__="jr2_payments"
    id: Mapped[str]=ident()
    number: Mapped[str]=mapped_column(String(100),unique=True)
    posted_on: Mapped[str]=mapped_column(String(10),index=True)
    payer: Mapped[str]=mapped_column(String(140))
    amount: Mapped[int]=mapped_column(BigInteger)
    note: Mapped[str]=mapped_column(String(300),default="")
    actor_id: Mapped[str]=fk("users")
    original_id: Mapped[str|None]=fk("payments",True)
    __table_args__=(CheckConstraint("amount<>0"),)

class Allocation(Version,Base):
    __tablename__="jr2_allocations"
    id: Mapped[str]=ident()
    payment_id: Mapped[str]=fk("payments")
    sale_id: Mapped[str]=fk("sales")
    amount: Mapped[int]=mapped_column(BigInteger)
    actor_id: Mapped[str]=fk("users")
    __table_args__=(CheckConstraint("amount<>0"),)

class Change(Version,Base):
    __tablename__="jr2_adjustments"
    id: Mapped[str]=ident()
    sale_id: Mapped[str]=fk("sales")
    amount: Mapped[int]=mapped_column(BigInteger)
    effective_on: Mapped[str]=mapped_column(String(10))
    reason: Mapped[str]=mapped_column(String(300))
    actor_id: Mapped[str]=fk("users")
    lines: Mapped[list]=mapped_column(JSON)

class Draft(Version,Base):
    __tablename__="jr2_drafts"
    id: Mapped[str]=ident()
    actor_id: Mapped[str]=fk("users")
    kind: Mapped[str]=mapped_column(String(20))
    status: Mapped[str]=mapped_column(String(20),default="待确认")
    origin: Mapped[str]=mapped_column(String(20))
    model_name: Mapped[str]=mapped_column(String(160))
    payload_enc: Mapped[str]=mapped_column(Text)
    result: Mapped[dict|None]=mapped_column(JSON)
    request_key: Mapped[str]=mapped_column(String(128))
    fingerprint: Mapped[str]=mapped_column(String(64))
    __table_args__=(UniqueConstraint("actor_id","request_key"),)

class Audit(Base):
    __tablename__="jr2_audit"
    id: Mapped[str]=ident()
    at: Mapped[str]=mapped_column(String(40),default=now,index=True)
    actor_id: Mapped[str]=mapped_column(String(48))
    event: Mapped[str]=mapped_column(String(64))
    target: Mapped[str]=mapped_column(String(128),default="")
    detail: Mapped[str]=mapped_column(String(250),default="")
    trace: Mapped[str]=mapped_column(String(48),default="")

class Token(Version,Base):
    __tablename__="jr2_tokens"
    id: Mapped[str]=ident()
    token_tag: Mapped[str]=mapped_column(String(64),unique=True)
    user_id: Mapped[str]=fk("users")
    label: Mapped[str]=mapped_column(String(48))
    allow_draft: Mapped[bool]=mapped_column(default=False)
    expires_at: Mapped[int]=mapped_column(BigInteger)
    auth_version: Mapped[int]
    enabled: Mapped[bool]=mapped_column(default=True)

class RequestLog(Base):
    __tablename__="jr2_requests"
    id: Mapped[str]=ident()
    actor_id: Mapped[str]=mapped_column(String(48))
    key: Mapped[str]=mapped_column(String(128))
    payload_hash: Mapped[str]=mapped_column(String(64))
    reply: Mapped[dict]=mapped_column(JSON)
    __table_args__=(UniqueConstraint("actor_id","key"),)


class PersonalFolder(Version,Base):
    """Root and child directory assignments. Names stay out of server paths."""
    __tablename__="jr2_personal_folders"
    id: Mapped[str]=ident()
    actor_id: Mapped[str]=fk("users")
    parent_id: Mapped[str]=mapped_column(String(48),default="")
    name_enc: Mapped[str]=mapped_column(Text)
    name_tag: Mapped[str]=mapped_column(String(64))
    removed: Mapped[bool]=mapped_column(default=False)
    __table_args__=(UniqueConstraint("actor_id","parent_id","name_tag"),)


class TaskRun(Version,Base):
    __tablename__="jr2_task_runs"
    id: Mapped[str]=ident()
    actor_id: Mapped[str]=fk("users")
    thread: Mapped[str]=mapped_column(String(48),index=True)
    channel: Mapped[str]=mapped_column(String(16))
    profile: Mapped[str]=mapped_column(String(48),default="")
    folder: Mapped[str]=mapped_column(String(48),default="")
    fingerprint: Mapped[str]=mapped_column(String(64))
    control: Mapped[str]=mapped_column(String(64))
    request_key: Mapped[str]=mapped_column(String(128))
    state: Mapped[str]=mapped_column(String(24))
    label_enc: Mapped[str]=mapped_column(Text)
    progress_enc: Mapped[str]=mapped_column(Text,default="")
    checkpoint: Mapped[dict|None]=mapped_column(JSON)
    risk: Mapped[bool]=mapped_column(default=False)
    has_images: Mapped[bool]=mapped_column(default=False)
    lease: Mapped[str]=mapped_column(String(48))
    updated: Mapped[str]=mapped_column(String(40),default=now)
    __table_args__=(UniqueConstraint("actor_id","request_key"),Index("jr2_actor_queue","actor_id","state","updated"))


class AgentMemory(Version,Base):
    __tablename__="jr2_agent_memory"
    id: Mapped[str]=ident()
    actor_id: Mapped[str]=fk("users")
    channel: Mapped[str]=mapped_column(String(16))
    profile: Mapped[str]=mapped_column(String(48),default="")
    folder: Mapped[str]=mapped_column(String(48),default="")
    fingerprint: Mapped[str]=mapped_column(String(64))
    content_enc: Mapped[str]=mapped_column(Text)
    enabled: Mapped[bool]=mapped_column(default=True)
    updated: Mapped[str]=mapped_column(String(40),default=now)
    __table_args__=(Index("jr2_personal_memory","actor_id","folder","profile","channel"),)


class Workflow(Version,Base):
    """A personal instruction and time rule. Only the owner can maintain it."""
    __tablename__="jr2_workflows"
    id: Mapped[str]=ident()
    actor_id: Mapped[str]=fk("users")
    spec_enc: Mapped[str]=mapped_column(JSON)
    stamp: Mapped[str]=mapped_column(String(64))
    folder: Mapped[str]=mapped_column(String(48),default="")
    enabled: Mapped[bool]=mapped_column(default=True)
    removed: Mapped[bool]=mapped_column(default=False)
    due: Mapped[int]=mapped_column(BigInteger,default=0)
    updated: Mapped[str]=mapped_column(String(40),default=now)
    __table_args__=(Index("jr2_schedule_due","enabled","removed","due"),)


class WorkflowRun(Version,Base):
    __tablename__="jr2_workflow_runs"
    id: Mapped[str]=ident()
    flow_id: Mapped[str]=fk("workflows")
    revision: Mapped[int]
    slot: Mapped[str]=mapped_column(String(96))
    business_day: Mapped[str]=mapped_column(String(10))
    state: Mapped[str]=mapped_column(String(24))
    progress: Mapped[int]=mapped_column(default=0)
    result: Mapped[dict]=mapped_column(JSON,default=dict)
    lease: Mapped[str]=mapped_column(String(48),default="")
    updated: Mapped[str]=mapped_column(String(40),default=now)
    __table_args__=(UniqueConstraint("flow_id","slot"),Index("jr2_scheduling","state","created_at"))


class CodeProject(Version,Base):
    __tablename__="jr2_code_projects"
    id: Mapped[str]=ident()
    actor_id: Mapped[str]=fk("users")
    folder: Mapped[str]=mapped_column(String(48),default="")
    name_enc: Mapped[str]=mapped_column(Text)
    source: Mapped[str]=mapped_column(String(48),default="")
    original: Mapped[dict]=mapped_column(JSON)
    tree: Mapped[dict]=mapped_column(JSON)
    revision: Mapped[str]=mapped_column(String(64),default="")
    removed: Mapped[bool]=mapped_column(default=False)
    updated: Mapped[str]=mapped_column(String(40),default=now)


class CodeEvent(Version,Base):
    __tablename__="jr2_code_events"
    id: Mapped[str]=ident()
    project: Mapped[str]=fk("code_projects")
    revision: Mapped[int]
    kind: Mapped[str]=mapped_column(String(24))
    details: Mapped[dict]=mapped_column(JSON)
    __table_args__=(Index("jr2_code_activity","project","created_at"),)
