-- fin_site_config (S4-FIN-004). Money is an integer number of cents.
CREATE TABLE IF NOT EXISTS fin_site_config (
	id UUID NOT NULL, 
	org_id UUID NOT NULL, 
	site_id UUID NOT NULL, 
	timezone VARCHAR(64) DEFAULT 'Asia/Shanghai' NOT NULL, 
	grace_days INTEGER DEFAULT 3 NOT NULL, 
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	created_by UUID, 
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, 
	deleted_at TIMESTAMP WITH TIME ZONE, 
	PRIMARY KEY (id), 
	CONSTRAINT ck_site_config_grace_days CHECK (grace_days >= 0 AND grace_days <= 60), 
	UNIQUE (site_id)
);
CREATE INDEX IF NOT EXISTS ix_fin_site_config_org_id ON fin_site_config (org_id);
