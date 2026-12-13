-- fin_payment_item (S4-FIN-004). Money is an integer number of cents.
CREATE TABLE IF NOT EXISTS fin_payment_item (
	id UUID NOT NULL, 
	org_id UUID NOT NULL, 
	site_id UUID NOT NULL, 
	plan_id UUID NOT NULL, 
	seq INTEGER NOT NULL, 
	due_date DATE NOT NULL, 
	amount_cents INTEGER NOT NULL, 
	received_cents INTEGER DEFAULT 0 NOT NULL, 
	waived_cents INTEGER DEFAULT 0 NOT NULL, 
	status VARCHAR(24) DEFAULT 'pending' NOT NULL, 
	overdue_days INTEGER, 
	settled_on DATE, 
	waive_approval_no VARCHAR(60), 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	created_by UUID, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_payment_item_plan_seq UNIQUE (plan_id, seq), 
	CONSTRAINT ck_payment_item_status CHECK (status IN ('pending', 'partially_received', 'received', 'overdue', 'waived', 'cancelled')), 
	CONSTRAINT ck_payment_item_amount_positive CHECK (amount_cents > 0), 
	CONSTRAINT ck_payment_item_received_non_negative CHECK (received_cents >= 0), 
	CONSTRAINT ck_payment_item_waived_non_negative CHECK (waived_cents >= 0), 
	CONSTRAINT ck_payment_item_within_amount CHECK (received_cents + waived_cents <= amount_cents), 
	CONSTRAINT ck_payment_item_overdue_days CHECK (overdue_days IS NULL OR overdue_days >= 0), 
	FOREIGN KEY(plan_id) REFERENCES fin_payment_plan (id)
);
CREATE INDEX IF NOT EXISTS ix_fin_payment_item_org_id ON fin_payment_item (org_id);
CREATE INDEX IF NOT EXISTS ix_fin_payment_item_plan_id ON fin_payment_item (plan_id);
CREATE INDEX IF NOT EXISTS ix_fin_payment_item_site_id ON fin_payment_item (site_id);
CREATE INDEX IF NOT EXISTS ix_fin_payment_item_status ON fin_payment_item (status);
CREATE INDEX IF NOT EXISTS ix_payment_item_site_due ON fin_payment_item (site_id, due_date);
