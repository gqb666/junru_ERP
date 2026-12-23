CREATE TABLE jr2_audit (
	id VARCHAR(48) NOT NULL,
	at VARCHAR(40) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	event VARCHAR(64) NOT NULL,
	target VARCHAR(128) NOT NULL,
	detail VARCHAR(250) NOT NULL,
	trace VARCHAR(48) NOT NULL,
	PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_audit_at ON jr2_audit (at);

CREATE TABLE jr2_departments (
	id VARCHAR(48) NOT NULL,
	name VARCHAR(64) NOT NULL,
	enabled BOOL NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE jr2_providers (
	id VARCHAR(48) NOT NULL,
	name VARCHAR(80) NOT NULL,
	base_url VARCHAR(512) NOT NULL,
	key_cipher TEXT NOT NULL,
	models JSON NOT NULL,
	enabled BOOL NOT NULL,
	vision BOOL NOT NULL,
	verified_at VARCHAR(40),
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE jr2_requests (
	id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	`key` VARCHAR(128) NOT NULL,
	payload_hash VARCHAR(64) NOT NULL,
	reply JSON NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (actor_id, `key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE jr2_workspace (
	id VARCHAR(48) NOT NULL,
	revision BIGINT NOT NULL,
	options JSON NOT NULL,
	PRIMARY KEY (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE jr2_model_rules (
	id VARCHAR(48) NOT NULL,
	scope VARCHAR(16) NOT NULL,
	scope_id VARCHAR(48) NOT NULL,
	provider_id VARCHAR(48),
	model VARCHAR(160) NOT NULL,
	mode VARCHAR(16) NOT NULL,
	quota INTEGER NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (scope, scope_id),
	FOREIGN KEY(provider_id) REFERENCES jr2_providers (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_model_rules_provider_id ON jr2_model_rules (provider_id);

CREATE TABLE jr2_users (
	id VARCHAR(48) NOT NULL,
	username VARCHAR(60) NOT NULL,
	name VARCHAR(60) NOT NULL,
	department_id VARCHAR(48) NOT NULL,
	team VARCHAR(48) NOT NULL,
	`role` VARCHAR(24) NOT NULL,
	enabled BOOL NOT NULL,
	pw_hash VARCHAR(255),
	auth_version INTEGER NOT NULL,
	must_change BOOL NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (username),
	FOREIGN KEY(department_id) REFERENCES jr2_departments (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_users_department_id ON jr2_users (department_id);

CREATE TABLE jr2_agent_memory (
	id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	channel VARCHAR(16) NOT NULL,
	profile VARCHAR(48) NOT NULL,
	folder VARCHAR(48) NOT NULL,
	fingerprint VARCHAR(64) NOT NULL,
	content_enc TEXT NOT NULL,
	enabled BOOL NOT NULL,
	updated VARCHAR(40) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_agent_memory_actor_id ON jr2_agent_memory (actor_id);

CREATE INDEX jr2_personal_memory ON jr2_agent_memory (actor_id, folder, profile, channel);

CREATE TABLE jr2_code_projects (
	id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	folder VARCHAR(48) NOT NULL,
	name_enc TEXT NOT NULL,
	source VARCHAR(48) NOT NULL,
	original JSON NOT NULL,
	tree JSON NOT NULL,
	revision VARCHAR(64) NOT NULL,
	removed BOOL NOT NULL,
	updated VARCHAR(40) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_code_projects_actor_id ON jr2_code_projects (actor_id);

CREATE TABLE jr2_customers (
	id VARCHAR(48) NOT NULL,
	name VARCHAR(140) NOT NULL,
	owner_id VARCHAR(48) NOT NULL,
	team VARCHAR(48) NOT NULL,
	contact VARCHAR(64) NOT NULL,
	phone_enc TEXT NOT NULL,
	phone_tag VARCHAR(64) NOT NULL,
	phone_mask VARCHAR(32) NOT NULL,
	source VARCHAR(64) NOT NULL,
	acquired_on VARCHAR(10) NOT NULL,
	stage VARCHAR(24) NOT NULL,
	bucket VARCHAR(16) NOT NULL,
	next_on VARCHAR(10),
	note TEXT NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(owner_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_customers_name ON jr2_customers (name);

CREATE INDEX ix_jr2_customers_owner_id ON jr2_customers (owner_id);

CREATE INDEX ix_jr2_customers_phone_tag ON jr2_customers (phone_tag);

CREATE TABLE jr2_drafts (
	id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	kind VARCHAR(20) NOT NULL,
	status VARCHAR(20) NOT NULL,
	origin VARCHAR(20) NOT NULL,
	model_name VARCHAR(160) NOT NULL,
	payload_enc TEXT NOT NULL,
	result JSON,
	request_key VARCHAR(128) NOT NULL,
	fingerprint VARCHAR(64) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (actor_id, request_key),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_drafts_actor_id ON jr2_drafts (actor_id);

CREATE TABLE jr2_goals (
	id VARCHAR(48) NOT NULL,
	month VARCHAR(7) NOT NULL,
	owner_id VARCHAR(48) NOT NULL,
	target BIGINT NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (month, owner_id),
	FOREIGN KEY(owner_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_goals_owner_id ON jr2_goals (owner_id);

CREATE TABLE jr2_model_usage (
	id VARCHAR(48) NOT NULL,
	user_id VARCHAR(48) NOT NULL,
	date VARCHAR(10) NOT NULL,
	rule_id VARCHAR(48) NOT NULL,
	calls INTEGER NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (user_id, date, rule_id),
	FOREIGN KEY(user_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_model_usage_user_id ON jr2_model_usage (user_id);

CREATE TABLE jr2_payments (
	id VARCHAR(48) NOT NULL,
	number VARCHAR(100) NOT NULL,
	posted_on VARCHAR(10) NOT NULL,
	payer VARCHAR(140) NOT NULL,
	amount BIGINT NOT NULL,
	note VARCHAR(300) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	original_id VARCHAR(48),
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	CHECK (amount<>0),
	UNIQUE (number),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id),
	FOREIGN KEY(original_id) REFERENCES jr2_payments (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_payments_actor_id ON jr2_payments (actor_id);

CREATE INDEX ix_jr2_payments_original_id ON jr2_payments (original_id);

CREATE INDEX ix_jr2_payments_posted_on ON jr2_payments (posted_on);

CREATE TABLE jr2_personal_folders (
	id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	parent_id VARCHAR(48) NOT NULL,
	name_enc TEXT NOT NULL,
	name_tag VARCHAR(64) NOT NULL,
	removed BOOL NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (actor_id, parent_id, name_tag),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_personal_folders_actor_id ON jr2_personal_folders (actor_id);

CREATE TABLE jr2_task_runs (
	id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	thread VARCHAR(48) NOT NULL,
	channel VARCHAR(16) NOT NULL,
	profile VARCHAR(48) NOT NULL,
	folder VARCHAR(48) NOT NULL,
	fingerprint VARCHAR(64) NOT NULL,
	control VARCHAR(64) NOT NULL,
	request_key VARCHAR(128) NOT NULL,
	state VARCHAR(24) NOT NULL,
	label_enc TEXT NOT NULL,
	progress_enc TEXT NOT NULL,
	checkpoint JSON,
	risk BOOL NOT NULL,
	has_images BOOL NOT NULL,
	lease VARCHAR(48) NOT NULL,
	updated VARCHAR(40) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (actor_id, request_key),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_task_runs_actor_id ON jr2_task_runs (actor_id);

CREATE INDEX ix_jr2_task_runs_thread ON jr2_task_runs (thread);

CREATE INDEX jr2_actor_queue ON jr2_task_runs (actor_id, state, updated);

CREATE TABLE jr2_tokens (
	id VARCHAR(48) NOT NULL,
	token_tag VARCHAR(64) NOT NULL,
	user_id VARCHAR(48) NOT NULL,
	label VARCHAR(48) NOT NULL,
	allow_draft BOOL NOT NULL,
	expires_at BIGINT NOT NULL,
	auth_version INTEGER NOT NULL,
	enabled BOOL NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (token_tag),
	FOREIGN KEY(user_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_tokens_user_id ON jr2_tokens (user_id);

CREATE TABLE jr2_workflows (
	id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	spec_enc JSON NOT NULL,
	stamp VARCHAR(64) NOT NULL,
	folder VARCHAR(48) NOT NULL,
	enabled BOOL NOT NULL,
	removed BOOL NOT NULL,
	due BIGINT NOT NULL,
	updated VARCHAR(40) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_workflows_actor_id ON jr2_workflows (actor_id);

CREATE INDEX jr2_schedule_due ON jr2_workflows (enabled, removed, due);

CREATE TABLE jr2_budgets (
	id VARCHAR(48) NOT NULL,
	month VARCHAR(7) NOT NULL,
	customer_id VARCHAR(48) NOT NULL,
	owner_id VARCHAR(48) NOT NULL,
	bucket VARCHAR(16) NOT NULL,
	sales BIGINT,
	cash BIGINT,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (month, owner_id, customer_id),
	FOREIGN KEY(customer_id) REFERENCES jr2_customers (id),
	FOREIGN KEY(owner_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_budgets_customer_id ON jr2_budgets (customer_id);

CREATE INDEX ix_jr2_budgets_month ON jr2_budgets (month);

CREATE INDEX ix_jr2_budgets_owner_id ON jr2_budgets (owner_id);

CREATE TABLE jr2_code_events (
	id VARCHAR(48) NOT NULL,
	project VARCHAR(48) NOT NULL,
	revision INTEGER NOT NULL,
	kind VARCHAR(24) NOT NULL,
	details JSON NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(project) REFERENCES jr2_code_projects (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_code_events_project ON jr2_code_events (project);

CREATE INDEX jr2_code_activity ON jr2_code_events (project, created_at);

CREATE TABLE jr2_follow (
	id VARCHAR(48) NOT NULL,
	customer_id VARCHAR(48) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	date VARCHAR(10) NOT NULL,
	content TEXT NOT NULL,
	stage VARCHAR(20) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(customer_id) REFERENCES jr2_customers (id),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_follow_actor_id ON jr2_follow (actor_id);

CREATE INDEX ix_jr2_follow_customer_id ON jr2_follow (customer_id);

CREATE TABLE jr2_inquiries (
	id VARCHAR(48) NOT NULL,
	date VARCHAR(10) NOT NULL,
	account VARCHAR(128) NOT NULL,
	platform VARCHAR(64) NOT NULL,
	team VARCHAR(48) NOT NULL,
	owner_id VARCHAR(48) NOT NULL,
	created_by VARCHAR(48) NOT NULL,
	phone_enc TEXT NOT NULL,
	phone_tag VARCHAR(64) NOT NULL,
	phone_mask VARCHAR(32) NOT NULL,
	customer_id VARCHAR(48) NOT NULL,
	status VARCHAR(16) NOT NULL,
	first_id VARCHAR(48),
	first_key VARCHAR(64),
	assigned VARCHAR(16) NOT NULL,
	origin VARCHAR(20) NOT NULL,
	reason VARCHAR(320) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(owner_id) REFERENCES jr2_users (id),
	FOREIGN KEY(created_by) REFERENCES jr2_users (id),
	FOREIGN KEY(customer_id) REFERENCES jr2_customers (id),
	FOREIGN KEY(first_id) REFERENCES jr2_inquiries (id),
	UNIQUE (first_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_inquiries_created_by ON jr2_inquiries (created_by);

CREATE INDEX ix_jr2_inquiries_customer_id ON jr2_inquiries (customer_id);

CREATE INDEX ix_jr2_inquiries_date ON jr2_inquiries (date);

CREATE INDEX ix_jr2_inquiries_first_id ON jr2_inquiries (first_id);

CREATE INDEX ix_jr2_inquiries_owner_id ON jr2_inquiries (owner_id);

CREATE INDEX ix_jr2_inquiries_phone_tag ON jr2_inquiries (phone_tag);

CREATE INDEX jr2_inquiry_person ON jr2_inquiries (platform, account);

CREATE TABLE jr2_workflow_runs (
	id VARCHAR(48) NOT NULL,
	flow_id VARCHAR(48) NOT NULL,
	revision INTEGER NOT NULL,
	slot VARCHAR(96) NOT NULL,
	business_day VARCHAR(10) NOT NULL,
	state VARCHAR(24) NOT NULL,
	progress INTEGER NOT NULL,
	result JSON NOT NULL,
	lease VARCHAR(48) NOT NULL,
	updated VARCHAR(40) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (flow_id, slot),
	FOREIGN KEY(flow_id) REFERENCES jr2_workflows (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_workflow_runs_flow_id ON jr2_workflow_runs (flow_id);

CREATE INDEX jr2_scheduling ON jr2_workflow_runs (state, created_at);

CREATE TABLE jr2_sales (
	id VARCHAR(48) NOT NULL,
	number VARCHAR(100) NOT NULL,
	customer_id VARCHAR(48) NOT NULL,
	signed_on VARCHAR(10) NOT NULL,
	unit VARCHAR(140) NOT NULL,
	payment_terms VARCHAR(160) NOT NULL,
	owner_id VARCHAR(48) NOT NULL,
	team VARCHAR(48) NOT NULL,
	channel VARCHAR(64) NOT NULL,
	inquiry_id VARCHAR(48),
	category VARCHAR(16) NOT NULL,
	amount BIGINT NOT NULL,
	discount BIGINT NOT NULL,
	status VARCHAR(24) NOT NULL,
	note TEXT NOT NULL,
	reviewed_by VARCHAR(48),
	reviewed_at VARCHAR(40),
	review_note VARCHAR(256) NOT NULL,
	origin VARCHAR(20) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	CHECK (amount>0 AND discount>=0),
	UNIQUE (number),
	FOREIGN KEY(customer_id) REFERENCES jr2_customers (id),
	FOREIGN KEY(owner_id) REFERENCES jr2_users (id),
	FOREIGN KEY(inquiry_id) REFERENCES jr2_inquiries (id),
	FOREIGN KEY(reviewed_by) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_sales_customer_id ON jr2_sales (customer_id);

CREATE INDEX ix_jr2_sales_inquiry_id ON jr2_sales (inquiry_id);

CREATE INDEX ix_jr2_sales_owner_id ON jr2_sales (owner_id);

CREATE INDEX ix_jr2_sales_reviewed_by ON jr2_sales (reviewed_by);

CREATE INDEX ix_jr2_sales_signed_on ON jr2_sales (signed_on);

CREATE TABLE jr2_adjustments (
	id VARCHAR(48) NOT NULL,
	sale_id VARCHAR(48) NOT NULL,
	amount BIGINT NOT NULL,
	effective_on VARCHAR(10) NOT NULL,
	reason VARCHAR(300) NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	`lines` JSON NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	FOREIGN KEY(sale_id) REFERENCES jr2_sales (id),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_adjustments_actor_id ON jr2_adjustments (actor_id);

CREATE INDEX ix_jr2_adjustments_sale_id ON jr2_adjustments (sale_id);

CREATE TABLE jr2_allocations (
	id VARCHAR(48) NOT NULL,
	payment_id VARCHAR(48) NOT NULL,
	sale_id VARCHAR(48) NOT NULL,
	amount BIGINT NOT NULL,
	actor_id VARCHAR(48) NOT NULL,
	version INTEGER NOT NULL,
	created_at VARCHAR(40) NOT NULL,
	PRIMARY KEY (id),
	CHECK (amount<>0),
	FOREIGN KEY(payment_id) REFERENCES jr2_payments (id),
	FOREIGN KEY(sale_id) REFERENCES jr2_sales (id),
	FOREIGN KEY(actor_id) REFERENCES jr2_users (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_allocations_actor_id ON jr2_allocations (actor_id);

CREATE INDEX ix_jr2_allocations_payment_id ON jr2_allocations (payment_id);

CREATE INDEX ix_jr2_allocations_sale_id ON jr2_allocations (sale_id);

CREATE TABLE jr2_lines (
	id VARCHAR(48) NOT NULL,
	sale_id VARCHAR(48) NOT NULL,
	seq INTEGER NOT NULL,
	product VARCHAR(16) NOT NULL,
	gross BIGINT NOT NULL,
	net BIGINT NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (sale_id, seq),
	CHECK (net>=0 AND gross>0),
	FOREIGN KEY(sale_id) REFERENCES jr2_sales (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE INDEX ix_jr2_lines_sale_id ON jr2_lines (sale_id);
