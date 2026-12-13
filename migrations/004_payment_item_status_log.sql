-- fin_payment_item_status_log (S4-FIN-004). Money is an integer number of cents.
CREATE TABLE IF NOT EXISTS fin_payment_item_status_log (
	id UUID NOT NULL, 
	item_id UUID NOT NULL, 
	org_id UUID NOT NULL, 
	site_id UUID NOT NULL, 
	from_status VARCHAR(24) NOT NULL, 
	to_status VARCHAR(24) NOT NULL, 
	trigger_source VARCHAR(40) NOT NULL, 
	operator_id UUID, 
	task_name VARCHAR(60), 
	detail VARCHAR(200), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_status_log_from CHECK (from_status IN ('pending', 'partially_received', 'received', 'overdue', 'waived', 'cancelled')), 
	CONSTRAINT ck_status_log_to CHECK (to_status IN ('pending', 'partially_received', 'received', 'overdue', 'waived', 'cancelled')), 
	CONSTRAINT ck_status_log_actual_change CHECK (from_status <> to_status), 
	FOREIGN KEY(item_id) REFERENCES fin_payment_item (id)
);
CREATE INDEX IF NOT EXISTS ix_fin_payment_item_status_log_item_id ON fin_payment_item_status_log (item_id);
