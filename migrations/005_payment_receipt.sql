-- fin_payment_receipt (S4-FIN-004). Money is an integer number of cents.
CREATE TABLE IF NOT EXISTS fin_payment_receipt (
	id UUID NOT NULL, 
	org_id UUID NOT NULL, 
	site_id UUID NOT NULL, 
	item_id UUID NOT NULL, 
	amount_cents INTEGER NOT NULL, 
	settle_date DATE NOT NULL, 
	trigger_source VARCHAR(40) NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	created_by UUID, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_payment_receipt_amount_positive CHECK (amount_cents > 0), 
	FOREIGN KEY(item_id) REFERENCES fin_payment_item (id)
);
CREATE INDEX IF NOT EXISTS ix_fin_payment_receipt_item_id ON fin_payment_receipt (item_id);
CREATE INDEX IF NOT EXISTS ix_fin_payment_receipt_org_id ON fin_payment_receipt (org_id);
CREATE INDEX IF NOT EXISTS ix_fin_payment_receipt_site_id ON fin_payment_receipt (site_id);
