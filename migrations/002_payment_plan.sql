-- fin_payment_plan (S4-FIN-004). Money is an integer number of cents.
CREATE TABLE IF NOT EXISTS fin_payment_plan (
	id UUID NOT NULL, 
	org_id UUID NOT NULL, 
	site_id UUID NOT NULL, 
	contract_id UUID NOT NULL, 
	total_cents INTEGER NOT NULL, 
	status VARCHAR(24) DEFAULT 'active' NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	created_by UUID, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_fin_payment_plan_contract_id ON fin_payment_plan (contract_id);
CREATE INDEX IF NOT EXISTS ix_fin_payment_plan_org_id ON fin_payment_plan (org_id);
CREATE INDEX IF NOT EXISTS ix_fin_payment_plan_site_id ON fin_payment_plan (site_id);
