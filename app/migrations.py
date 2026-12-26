"""Additive migrations; existing tenant and financial records are never reseeded."""

V2 = '''
CREATE TABLE portal_accounts (
 user_id INTEGER NOT NULL REFERENCES users(id), tenant_id INTEGER NOT NULL REFERENCES tenants(id),
 company_id INTEGER NOT NULL REFERENCES companies(id), enabled INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL, PRIMARY KEY(user_id,tenant_id), UNIQUE(tenant_id)
);
CREATE TABLE contractors (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL,
 email TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', trade TEXT NOT NULL,
 agreement_document_id INTEGER REFERENCES documents(id), active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
);
CREATE TABLE contractor_accounts (
 user_id INTEGER NOT NULL REFERENCES users(id), contractor_id INTEGER NOT NULL UNIQUE REFERENCES contractors(id),
 company_id INTEGER NOT NULL REFERENCES companies(id), enabled INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL, PRIMARY KEY(user_id,contractor_id)
);
CREATE TABLE account_invitations (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), email TEXT NOT NULL,
 name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('tenant','contractor')),
 target_id INTEGER NOT NULL, token_hash TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL,
 used_at TEXT, revoked INTEGER NOT NULL DEFAULT 0, created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE shared_documents (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 document_id INTEGER NOT NULL REFERENCES documents(id), shared_by INTEGER NOT NULL REFERENCES users(id),
 shared_at TEXT NOT NULL, revoked INTEGER NOT NULL DEFAULT 0, UNIQUE(document_id,contract_id)
);
CREATE TABLE portal_messages (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 sender_id INTEGER NOT NULL REFERENCES users(id), subject TEXT NOT NULL, body TEXT NOT NULL,
 document_id INTEGER REFERENCES documents(id), created_at TEXT NOT NULL
);
CREATE TABLE requests (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 kind TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL, requested_date TEXT,
 status TEXT NOT NULL DEFAULT 'open', response TEXT, responded_by INTEGER REFERENCES users(id),
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, responded_at TEXT
);
CREATE TABLE notifications (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), user_id INTEGER NOT NULL REFERENCES users(id),
 title TEXT NOT NULL, body TEXT NOT NULL, target TEXT NOT NULL, is_read INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE repair_updates (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), repair_id INTEGER NOT NULL REFERENCES repairs(id),
 user_id INTEGER NOT NULL REFERENCES users(id), message TEXT NOT NULL, document_id INTEGER REFERENCES documents(id),
 tenant_visible INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
);
CREATE TABLE work_orders (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), repair_id INTEGER NOT NULL REFERENCES repairs(id),
 contractor_id INTEGER NOT NULL REFERENCES contractors(id), scope TEXT NOT NULL, scheduled_for TEXT,
 status TEXT NOT NULL DEFAULT 'assigned', quote_cents INTEGER, quote_note TEXT, quote_status TEXT NOT NULL DEFAULT 'none',
 quoted_by INTEGER REFERENCES users(id), approved_by INTEGER REFERENCES users(id),
 completion_note TEXT, completion_document_id INTEGER REFERENCES documents(id),
 invoice_document_id INTEGER REFERENCES documents(id), completed_at TEXT,
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE credit_notes (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), invoice_id INTEGER NOT NULL REFERENCES invoices(id),
 amount_cents INTEGER NOT NULL CHECK(amount_cents>0), reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 created_by INTEGER NOT NULL REFERENCES users(id), reviewed_by INTEGER REFERENCES users(id), review_note TEXT,
 created_at TEXT NOT NULL, reviewed_at TEXT
);
CREATE TABLE payment_plans (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 title TEXT NOT NULL, total_cents INTEGER NOT NULL CHECK(total_cents>0), instalment_cents INTEGER NOT NULL CHECK(instalment_cents>0),
 first_due TEXT NOT NULL, interval_days INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending',
 created_by INTEGER NOT NULL REFERENCES users(id), approved_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE plan_instalments (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), plan_id INTEGER NOT NULL REFERENCES payment_plans(id),
 due_date TEXT NOT NULL, amount_cents INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'open',
 payment_proof_id INTEGER REFERENCES payment_proofs(id), paid_at TEXT
);
CREATE TABLE published_statements (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), settlement_id INTEGER NOT NULL REFERENCES settlements(id),
 contract_id INTEGER NOT NULL REFERENCES contracts(id), document_id INTEGER NOT NULL REFERENCES documents(id),
 published_by INTEGER NOT NULL REFERENCES users(id), published_at TEXT NOT NULL,
 UNIQUE(settlement_id,contract_id)
);
CREATE TABLE job_runs (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), run_on TEXT NOT NULL,
 created_at TEXT NOT NULL, result TEXT NOT NULL, UNIQUE(company_id,run_on)
);
CREATE INDEX portal_contract_access ON portal_accounts(user_id,tenant_id,enabled);
CREATE INDEX portal_messages_contract ON portal_messages(contract_id,id);
CREATE INDEX notification_inbox ON notifications(user_id,is_read);
CREATE INDEX work_order_contractor ON work_orders(contractor_id,status);
CREATE TRIGGER portal_message_no_update BEFORE UPDATE ON portal_messages BEGIN SELECT RAISE(ABORT,'Messages are immutable'); END;
CREATE TRIGGER portal_message_no_delete BEFORE DELETE ON portal_messages BEGIN SELECT RAISE(ABORT,'Messages are immutable'); END;
CREATE TRIGGER repair_update_no_update BEFORE UPDATE ON repair_updates BEGIN SELECT RAISE(ABORT,'Repair updates are immutable'); END;
CREATE TRIGGER repair_update_no_delete BEFORE DELETE ON repair_updates BEGIN SELECT RAISE(ABORT,'Repair updates are immutable'); END;
'''

V3 = '''
CREATE UNIQUE INDEX installment_one_payment ON plan_instalments(payment_proof_id) WHERE payment_proof_id IS NOT NULL;
CREATE INDEX invoice_period_company ON invoices(company_id,period);
CREATE INDEX proof_invoice_status ON payment_proofs(invoice_id,status);
CREATE INDEX task_due_company ON tasks(company_id,status,due_date);
CREATE INDEX repairs_company_status ON repairs(company_id,status,due_date);
CREATE TRIGGER credit_note_no_delete BEFORE DELETE ON credit_notes BEGIN SELECT RAISE(ABORT,'Credit notes are immutable'); END;
'''

V4 = '''
CREATE TABLE inspector_assignments (
 user_id INTEGER NOT NULL REFERENCES users(id), company_id INTEGER NOT NULL REFERENCES companies(id),
 property_id INTEGER NOT NULL REFERENCES properties(id), assigned_by INTEGER NOT NULL REFERENCES users(id),
 assigned_at TEXT NOT NULL, PRIMARY KEY(user_id,property_id)
);
CREATE INDEX inspector_property_access ON inspector_assignments(company_id,user_id,property_id);
'''

V5 = '''
CREATE TABLE contractor_agreement_submissions (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 contractor_id INTEGER NOT NULL REFERENCES contractors(id), document_id INTEGER NOT NULL REFERENCES documents(id),
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
 submitted_at TEXT NOT NULL, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT, review_note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX contractor_agreement_review ON contractor_agreement_submissions(company_id,status,id);
'''

V6 = '''
CREATE TABLE arrears_cases (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 contract_id INTEGER NOT NULL REFERENCES contracts(id), invoice_id INTEGER NOT NULL UNIQUE REFERENCES invoices(id),
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','paused','resolved','closed')),
 paused_until TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE arrears_events (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), case_id INTEGER NOT NULL REFERENCES arrears_cases(id),
 step TEXT NOT NULL, occurred_on TEXT NOT NULL, received_on TEXT, note TEXT NOT NULL DEFAULT '',
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX arrears_cases_company_status ON arrears_cases(company_id,status);
CREATE INDEX arrears_events_case ON arrears_events(case_id,id);
'''

V7 = '''
ALTER TABLE portal_messages ADD COLUMN thread_id INTEGER REFERENCES portal_messages(id);
CREATE INDEX portal_messages_thread ON portal_messages(contract_id,thread_id,id);
'''

V8 = '''
CREATE TABLE outbound_email_jobs (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 contract_id INTEGER NOT NULL REFERENCES contracts(id), invoice_id INTEGER NOT NULL REFERENCES invoices(id),
 kind TEXT NOT NULL CHECK(kind IN ('overdue_friendly','overdue_followup')),
 recipient TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sending','sent','failed','cancelled')),
 attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT NOT NULL, last_error TEXT,
 created_at TEXT NOT NULL, sent_at TEXT, UNIQUE(invoice_id,kind)
);
CREATE INDEX outbound_email_queue ON outbound_email_jobs(status,next_attempt_at,id);
CREATE INDEX outbound_email_company ON outbound_email_jobs(company_id,invoice_id,id);
'''

V9 = '''
ALTER TABLE outbound_email_jobs RENAME TO outbound_email_jobs_v8;
CREATE TABLE outbound_email_jobs (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 contract_id INTEGER NOT NULL REFERENCES contracts(id), invoice_id INTEGER NOT NULL REFERENCES invoices(id),
 kind TEXT NOT NULL CHECK(kind IN ('invoice_issued','overdue_friendly','overdue_followup')),
 recipient TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sending','sent','failed','cancelled')),
 attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT NOT NULL, last_error TEXT,
 created_at TEXT NOT NULL, sent_at TEXT, UNIQUE(invoice_id,kind)
);
INSERT INTO outbound_email_jobs SELECT * FROM outbound_email_jobs_v8;
DROP TABLE outbound_email_jobs_v8;
CREATE INDEX outbound_email_queue ON outbound_email_jobs(status,next_attempt_at,id);
CREATE INDEX outbound_email_company ON outbound_email_jobs(company_id,invoice_id,id);
'''

V10 = '''
CREATE TABLE service_charge_groups (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL,
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE service_charge_group_units (
 group_id INTEGER NOT NULL REFERENCES service_charge_groups(id),
 property_id INTEGER NOT NULL REFERENCES properties(id), share_percent REAL NOT NULL DEFAULT 0 CHECK(share_percent>=0 AND share_percent<=100),
 PRIMARY KEY(group_id,property_id)
);
ALTER TABLE cost_lines ADD COLUMN service_group_id INTEGER REFERENCES service_charge_groups(id);
ALTER TABLE cost_lines ADD COLUMN allocation_method TEXT NOT NULL DEFAULT 'tenancy_days'
 CHECK(allocation_method IN ('tenancy_days','equal','floor_area','fixed_percentage'));
CREATE TABLE published_statements_backup AS SELECT * FROM published_statements;
DROP TABLE published_statements;
CREATE TABLE settlements_rebuild (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 year INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'draft', snapshot TEXT NOT NULL,
 created_by INTEGER NOT NULL REFERENCES users(id), approved_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL,
 service_group_id INTEGER REFERENCES service_charge_groups(id)
);
INSERT INTO settlements_rebuild(id,company_id,property_id,year,status,snapshot,created_by,approved_by,created_at)
 SELECT id,company_id,property_id,year,status,snapshot,created_by,approved_by,created_at FROM settlements;
DROP TABLE settlements;
ALTER TABLE settlements_rebuild RENAME TO settlements;
CREATE UNIQUE INDEX settlement_property_year ON settlements(property_id,year) WHERE service_group_id IS NULL;
CREATE UNIQUE INDEX settlement_group_year ON settlements(service_group_id,year) WHERE service_group_id IS NOT NULL;
CREATE TABLE published_statements (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), settlement_id INTEGER NOT NULL REFERENCES settlements(id),
 contract_id INTEGER NOT NULL REFERENCES contracts(id), document_id INTEGER NOT NULL REFERENCES documents(id),
 published_by INTEGER NOT NULL REFERENCES users(id), published_at TEXT NOT NULL,
 UNIQUE(settlement_id,contract_id)
);
INSERT INTO published_statements SELECT * FROM published_statements_backup;
DROP TABLE published_statements_backup;
CREATE INDEX service_charge_group_company ON service_charge_groups(company_id,id);
CREATE INDEX service_charge_unit_property ON service_charge_group_units(property_id,group_id);
'''

V11 = '''
CREATE TABLE cost_lines_rebuild (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 year INTEGER NOT NULL, category TEXT NOT NULL, supplier TEXT NOT NULL, amount_cents INTEGER NOT NULL CHECK(amount_cents>0),
 document_id INTEGER REFERENCES documents(id), created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL,
 service_group_id INTEGER REFERENCES service_charge_groups(id),
 allocation_method TEXT NOT NULL DEFAULT 'tenancy_days' CHECK(allocation_method IN ('tenancy_days','equal','floor_area','fixed_percentage')),
 entry_method TEXT NOT NULL DEFAULT 'invoice' CHECK(entry_method IN ('invoice','manual','import'))
);
INSERT INTO cost_lines_rebuild(id,company_id,property_id,year,category,supplier,amount_cents,document_id,created_by,created_at,service_group_id,allocation_method,entry_method)
 SELECT id,company_id,property_id,year,category,supplier,amount_cents,document_id,created_by,created_at,service_group_id,allocation_method,'invoice' FROM cost_lines;
DROP TABLE cost_lines;
ALTER TABLE cost_lines_rebuild RENAME TO cost_lines;
'''

V12 = '''
CREATE TABLE contract_signature_requests (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 source_document_id INTEGER NOT NULL REFERENCES documents(id), completed_document_id INTEGER REFERENCES documents(id),
 envelope_id TEXT NOT NULL UNIQUE, status TEXT NOT NULL, tenant_email TEXT NOT NULL, landlord_email TEXT NOT NULL,
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT
);
CREATE INDEX signature_requests_contract ON contract_signature_requests(company_id,contract_id,id);
'''

V13 = '''
DROP TRIGGER IF EXISTS contract_identity_locked;
CREATE TRIGGER contract_identity_locked BEFORE UPDATE OF signed_on,company_id,property_id,tenant_id,start_date ON contracts
WHEN NOT (OLD.status='pending signature' AND NEW.status='active' AND NEW.company_id=OLD.company_id AND NEW.property_id=OLD.property_id AND NEW.tenant_id=OLD.tenant_id AND NEW.start_date=OLD.start_date AND NEW.end_date IS OLD.end_date)
BEGIN SELECT RAISE(ABORT,'Contract identity is locked'); END;
'''

V14 = '''
ALTER TABLE tenants ADD COLUMN archived_at TEXT;
'''


V15 = '''
CREATE TABLE owners (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL,
 email TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', payout_details TEXT NOT NULL DEFAULT '',
 archived_at TEXT, created_at TEXT NOT NULL
);
CREATE TABLE portfolios (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), owner_id INTEGER NOT NULL REFERENCES owners(id),
 name TEXT NOT NULL, fee_percent REAL NOT NULL DEFAULT 0 CHECK(fee_percent>=0 AND fee_percent<=100), created_at TEXT NOT NULL,
 UNIQUE(company_id,name)
);
ALTER TABLE properties ADD COLUMN portfolio_id INTEGER REFERENCES portfolios(id);
CREATE INDEX properties_portfolio ON properties(portfolio_id);
CREATE TABLE owner_accounts (
 user_id INTEGER NOT NULL REFERENCES users(id), owner_id INTEGER NOT NULL UNIQUE REFERENCES owners(id),
 company_id INTEGER NOT NULL REFERENCES companies(id), enabled INTEGER NOT NULL DEFAULT 1,
 created_at TEXT NOT NULL, PRIMARY KEY(user_id,owner_id)
);
CREATE TABLE owner_expenses (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
 property_id INTEGER REFERENCES properties(id), incurred_on TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL,
 amount_cents INTEGER NOT NULL CHECK(amount_cents>0), document_id INTEGER REFERENCES documents(id),
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE owner_statements (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), portfolio_id INTEGER NOT NULL REFERENCES portfolios(id),
 period TEXT NOT NULL, collected_cents INTEGER NOT NULL, fee_cents INTEGER NOT NULL, expenses_cents INTEGER NOT NULL,
 net_cents INTEGER NOT NULL, snapshot TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','published','paid')),
 created_by INTEGER NOT NULL REFERENCES users(id), published_at TEXT, paid_on TEXT, payout_reference TEXT,
 paid_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(portfolio_id,period)
);
CREATE TRIGGER owner_statement_frozen BEFORE UPDATE OF collected_cents,fee_cents,expenses_cents,net_cents,snapshot,period,portfolio_id ON owner_statements BEGIN SELECT RAISE(ABORT,'Owner statement figures are frozen'); END;
ALTER TABLE account_invitations RENAME TO account_invitations_v14;
CREATE TABLE account_invitations (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), email TEXT NOT NULL,
 name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('tenant','contractor','owner')),
 target_id INTEGER NOT NULL, token_hash TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL,
 used_at TEXT, revoked INTEGER NOT NULL DEFAULT 0, created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
INSERT INTO account_invitations SELECT id,company_id,email,name,kind,target_id,token_hash,expires_at,used_at,revoked,created_by,created_at FROM account_invitations_v14;
DROP TABLE account_invitations_v14;
'''

V16 = '''
CREATE TABLE sla_policies (
 company_id INTEGER NOT NULL REFERENCES companies(id), urgency TEXT NOT NULL CHECK(urgency IN ('Emergency','Urgent','Routine')),
 response_hours INTEGER NOT NULL CHECK(response_hours BETWEEN 1 AND 720), resolve_days INTEGER NOT NULL CHECK(resolve_days BETWEEN 1 AND 90),
 PRIMARY KEY(company_id,urgency)
);
ALTER TABLE repairs ADD COLUMN response_due_at TEXT;
ALTER TABLE repairs ADD COLUMN responded_at TEXT;
CREATE TABLE automation_rules (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL,
 trigger TEXT NOT NULL CHECK(trigger IN ('invoice_overdue','invoice_due_soon','contract_ending','repair_open','proof_pending')),
 days INTEGER NOT NULL CHECK(days BETWEEN 0 AND 365),
 action TEXT NOT NULL CHECK(action IN ('create_task','notify_staff','notify_tenant')),
 title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT 'Property team',
 enabled INTEGER NOT NULL DEFAULT 1, created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE automation_runs (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), rule_id INTEGER NOT NULL REFERENCES automation_rules(id) ON DELETE CASCADE,
 entity TEXT NOT NULL, entity_id INTEGER NOT NULL, summary TEXT NOT NULL, ran_at TEXT NOT NULL, UNIQUE(rule_id,entity,entity_id)
);
CREATE TABLE custom_fields (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 entity TEXT NOT NULL CHECK(entity IN ('tenant','property','contract','owner')), key TEXT NOT NULL, label TEXT NOT NULL,
 field_type TEXT NOT NULL DEFAULT 'text' CHECK(field_type IN ('text','number','date')), created_at TEXT NOT NULL, UNIQUE(company_id,entity,key)
);
CREATE TABLE custom_values (
 company_id INTEGER NOT NULL REFERENCES companies(id), field_id INTEGER NOT NULL REFERENCES custom_fields(id) ON DELETE CASCADE,
 entity_id INTEGER NOT NULL, value TEXT NOT NULL, PRIMARY KEY(field_id,entity_id)
);
CREATE TABLE doc_templates (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL,
 kind TEXT NOT NULL CHECK(kind IN ('Lease','Letter','Notice','Other')), body TEXT NOT NULL,
 archived INTEGER NOT NULL DEFAULT 0, created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(company_id,name)
);
CREATE TABLE owner_documents (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), owner_id INTEGER NOT NULL REFERENCES owners(id),
 document_id INTEGER NOT NULL REFERENCES documents(id), title TEXT NOT NULL, category TEXT NOT NULL,
 shared_by INTEGER NOT NULL REFERENCES users(id), from_owner INTEGER NOT NULL DEFAULT 0, shared_at TEXT NOT NULL,
 revoked INTEGER NOT NULL DEFAULT 0, UNIQUE(owner_id,document_id)
);
'''

V17 = '''
CREATE TABLE thread_states (
 thread_id INTEGER PRIMARY KEY REFERENCES portal_messages(id), company_id INTEGER NOT NULL REFERENCES companies(id),
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved')), assignee_id INTEGER REFERENCES users(id),
 updated_by INTEGER REFERENCES users(id), updated_at TEXT NOT NULL
);
CREATE TABLE canned_replies (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), title TEXT NOT NULL, body TEXT NOT NULL,
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(company_id,title)
);
'''

V18 = '''
CREATE TABLE lease_offers (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 tenant_id INTEGER NOT NULL REFERENCES tenants(id), template_id INTEGER REFERENCES doc_templates(id),
 start_date TEXT NOT NULL, end_date TEXT, basic_cents INTEGER NOT NULL, service_cents INTEGER NOT NULL DEFAULT 0, deposit_cents INTEGER NOT NULL DEFAULT 0,
 body TEXT NOT NULL, document_id INTEGER REFERENCES documents(id),
 status TEXT NOT NULL DEFAULT 'sent' CHECK(status IN ('sent','signed','returned','approved','declined','withdrawn')),
 sent_by INTEGER REFERENCES users(id), sent_at TEXT NOT NULL,
 signer_name TEXT, signed_at TEXT, signed_ip TEXT, signed_hash TEXT,
 response_note TEXT, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT,
 contract_id INTEGER REFERENCES contracts(id), final_document_id INTEGER REFERENCES documents(id)
);
CREATE INDEX lease_offers_company ON lease_offers(company_id,status);
'''

V19 = '''
CREATE TABLE company_logos (
 company_id INTEGER PRIMARY KEY REFERENCES companies(id), mime TEXT NOT NULL, data BLOB NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE invoice_revisions (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), invoice_id INTEGER NOT NULL REFERENCES invoices(id),
 revision INTEGER NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL, reason TEXT NOT NULL,
 edited_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(invoice_id,revision)
);
CREATE TRIGGER invoice_revision_no_update BEFORE UPDATE ON invoice_revisions BEGIN SELECT RAISE(ABORT,'Invoice revisions are immutable'); END;
CREATE TRIGGER invoice_revision_no_delete BEFORE DELETE ON invoice_revisions BEGIN SELECT RAISE(ABORT,'Invoice revisions are immutable'); END;
DROP TRIGGER invoice_no_update;
CREATE TRIGGER invoice_no_update BEFORE UPDATE ON invoices
WHEN NEW.id IS NOT OLD.id OR NEW.company_id IS NOT OLD.company_id OR NEW.contract_id IS NOT OLD.contract_id OR NEW.number IS NOT OLD.number OR NEW.period IS NOT OLD.period OR NEW.created_at IS NOT OLD.created_at
BEGIN SELECT RAISE(ABORT,'Issued invoices are immutable: only amounts, due date and lines can be revised, and every revision is kept'); END;
'''

V20 = '''
ALTER TABLE lease_offers ADD COLUMN form_fields TEXT;
ALTER TABLE lease_offers ADD COLUMN form_values TEXT;
ALTER TABLE lease_offers ADD COLUMN tenant_signature BLOB;
ALTER TABLE lease_offers ADD COLUMN tenant_signature_mode TEXT;
ALTER TABLE lease_offers ADD COLUMN landlord_signature BLOB;
ALTER TABLE lease_offers ADD COLUMN landlord_signature_mode TEXT;
ALTER TABLE lease_offers ADD COLUMN edited INTEGER NOT NULL DEFAULT 0;
'''


V21 = '''
CREATE TABLE company_signatures (
 company_id INTEGER PRIMARY KEY REFERENCES companies(id), signer_name TEXT NOT NULL, signer_title TEXT NOT NULL DEFAULT '',
 mode TEXT NOT NULL, data BLOB NOT NULL, updated_at TEXT NOT NULL
);
ALTER TABLE lease_offers ADD COLUMN landlord_signer_name TEXT;
ALTER TABLE lease_offers ADD COLUMN landlord_signer_title TEXT;
ALTER TABLE lease_offers ADD COLUMN landlord_signed_at TEXT;
'''


V22 = '''
ALTER TABLE companies ADD COLUMN review_invoices INTEGER NOT NULL DEFAULT 0;
ALTER TABLE invoices ADD COLUMN released_at TEXT;
UPDATE invoices SET released_at=created_at;
'''


V23 = '''
CREATE TABLE staff_invites (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), email TEXT NOT NULL, name TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','manager','finance','property','inspector')),
 token_hash TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL, used_at TEXT, revoked INTEGER NOT NULL DEFAULT 0,
 created_by INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX staff_invites_company ON staff_invites(company_id,revoked,used_at);
'''


V24 = '''
ALTER TABLE portfolios ADD COLUMN archived_at TEXT;
'''


V25 = '''
ALTER TABLE memberships RENAME TO memberships_v24;
CREATE TABLE memberships (
 user_id INTEGER REFERENCES users(id), company_id INTEGER REFERENCES companies(id),
 role TEXT NOT NULL CHECK(role IN ('admin','manager','finance','property','inspector','landlord')), PRIMARY KEY(user_id,company_id)
);
INSERT INTO memberships SELECT user_id,company_id,role FROM memberships_v24;
DROP TABLE memberships_v24;
ALTER TABLE tenants ADD COLUMN scope_owner_id INTEGER REFERENCES owners(id);
'''


# V26: privacy erasure after the retention period, and indexes for the hot company/contract lookups.
# Messages and repair notes stay immutable, except while app/privacy.py anonymises a former tenant (a row in privacy_erasure).
V26 = '''
ALTER TABLE tenants ADD COLUMN erased_at TEXT;
CREATE TABLE privacy_erasure (active INTEGER NOT NULL);
DROP TRIGGER IF EXISTS portal_message_no_update;
CREATE TRIGGER portal_message_no_update BEFORE UPDATE ON portal_messages WHEN NOT EXISTS (SELECT 1 FROM privacy_erasure) BEGIN SELECT RAISE(ABORT,'Messages are immutable'); END;
DROP TRIGGER IF EXISTS repair_update_no_update;
CREATE TRIGGER repair_update_no_update BEFORE UPDATE ON repair_updates WHEN NOT EXISTS (SELECT 1 FROM privacy_erasure) BEGIN SELECT RAISE(ABORT,'Repair updates are immutable'); END;
CREATE INDEX IF NOT EXISTS documents_company ON documents(company_id, contract_id);
CREATE INDEX IF NOT EXISTS payment_proofs_company ON payment_proofs(company_id, status);
CREATE INDEX IF NOT EXISTS portal_messages_company ON portal_messages(company_id, created_at);
CREATE INDEX IF NOT EXISTS communications_company ON communications(company_id, created_at);
CREATE INDEX IF NOT EXISTS requests_company ON requests(company_id, status);
CREATE INDEX IF NOT EXISTS repair_updates_repair ON repair_updates(repair_id);
CREATE INDEX IF NOT EXISTS ledger_contract ON ledger(contract_id);
CREATE INDEX IF NOT EXISTS tenants_email ON tenants(email);
'''


# V27: bank-statement import and matching, and the bank accounts tenants pay from (app/banking.py)
V27 = '''
CREATE TABLE tenant_bank_accounts (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), tenant_id INTEGER NOT NULL REFERENCES tenants(id),
 iban TEXT NOT NULL, holder TEXT NOT NULL DEFAULT '', source TEXT NOT NULL CHECK(source IN ('tenant','staff','learned')),
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(company_id,tenant_id,iban)
);
CREATE INDEX tenant_bank_accounts_iban ON tenant_bank_accounts(company_id, iban);
CREATE TABLE bank_imports (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), filename TEXT NOT NULL, format TEXT NOT NULL, sha256 TEXT NOT NULL,
 lines INTEGER NOT NULL DEFAULT 0, booked INTEGER NOT NULL DEFAULT 0, created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE bank_lines (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), import_id INTEGER NOT NULL REFERENCES bank_imports(id),
 dedupe TEXT NOT NULL, booked_on TEXT NOT NULL, amount_cents INTEGER NOT NULL, iban TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
 description TEXT NOT NULL DEFAULT '', bank_ref TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL CHECK(status IN ('booked','suggested','unmatched','ignored')), tenant_id INTEGER REFERENCES tenants(id), invoice_id INTEGER REFERENCES invoices(id),
 reason TEXT, decided_by INTEGER REFERENCES users(id), decided_at TEXT, created_at TEXT NOT NULL, UNIQUE(company_id,dedupe)
);
CREATE INDEX bank_lines_status ON bank_lines(company_id, status);
CREATE TABLE bank_bookings (line_id INTEGER NOT NULL REFERENCES bank_lines(id), ledger_id INTEGER NOT NULL UNIQUE REFERENCES ledger(id));
'''


# V28: landlords who collect the rent into their own bank account, and tenants who report "I have paid"
V28 = '''
ALTER TABLE owners ADD COLUMN collects_rent INTEGER NOT NULL DEFAULT 0;
ALTER TABLE bank_imports ADD COLUMN owner_id INTEGER REFERENCES owners(id);
ALTER TABLE bank_lines ADD COLUMN owner_id INTEGER REFERENCES owners(id);
CREATE TABLE payment_notices (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 invoice_id INTEGER NOT NULL REFERENCES invoices(id), amount_cents INTEGER NOT NULL CHECK(amount_cents>0), paid_on TEXT NOT NULL,
 iban TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'waiting' CHECK(status IN ('waiting','confirmed','withdrawn')),
 bank_line_id INTEGER REFERENCES bank_lines(id), created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, confirmed_at TEXT
);
CREATE INDEX payment_notices_invoice ON payment_notices(invoice_id, status);
'''


# V29: choose how bank matches are handled (automatic, or review first), and keep the statement file for the marked PDF
V29 = '''
ALTER TABLE companies ADD COLUMN bank_mode TEXT CHECK(bank_mode IN ('auto','review'));
ALTER TABLE owners ADD COLUMN bank_mode TEXT CHECK(bank_mode IN ('auto','review'));
ALTER TABLE bank_imports ADD COLUMN mode TEXT NOT NULL DEFAULT 'auto';
ALTER TABLE bank_lines ADD COLUMN certain INTEGER NOT NULL DEFAULT 0;
'''


# V30: every ticket has a priority. Repairs keep theirs in repairs.urgency; requests and conversations get one here.
# Values for all tickets: Emergency, Urgent, Routine (shown as Normal) and Low.
V30 = '''
ALTER TABLE requests ADD COLUMN priority TEXT NOT NULL DEFAULT 'Routine' CHECK(priority IN ('Emergency','Urgent','Routine','Low'));
ALTER TABLE thread_states ADD COLUMN priority TEXT NOT NULL DEFAULT 'Routine' CHECK(priority IN ('Emergency','Urgent','Routine','Low'));
'''


# V31: a tenant's video with a written request or complaint
V31 = '''
ALTER TABLE requests ADD COLUMN video_document_id INTEGER REFERENCES documents(id);
'''


# V32: one-time links to set a new password (app/password_reset.py)
V32 = '''
CREATE TABLE password_resets (
 id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id), token_hash TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL,
 used_at TEXT, created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, ip TEXT NOT NULL DEFAULT ''
);
CREATE INDEX password_resets_user ON password_resets(user_id, created_at);
CREATE INDEX password_resets_ip ON password_resets(ip, created_at);
'''


# V33: service agreements sent to contractors and signed electronically (app/contractor_agreements.py)
V33 = '''
CREATE TABLE contractor_offers (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contractor_id INTEGER NOT NULL REFERENCES contractors(id),
 body TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT,
 hourly_cents INTEGER NOT NULL, callout_cents INTEGER NOT NULL DEFAULT 0, emergency_percent INTEGER NOT NULL DEFAULT 0,
 quote_threshold_cents INTEGER NOT NULL DEFAULT 0, payment_days INTEGER NOT NULL DEFAULT 30, warranty_months INTEGER NOT NULL DEFAULT 6,
 status TEXT NOT NULL CHECK(status IN ('sent','returned','signed','approved','declined','withdrawn')),
 sent_by INTEGER REFERENCES users(id), sent_at TEXT NOT NULL,
 client_signature BLOB, client_signature_mode TEXT, client_signer_name TEXT, client_signer_title TEXT, client_signed_at TEXT,
 form_values TEXT, signer_name TEXT, signed_at TEXT, signed_ip TEXT, signed_hash TEXT, contractor_signature BLOB, contractor_signature_mode TEXT,
 response_note TEXT, reviewed_by INTEGER REFERENCES users(id), reviewed_at TEXT, final_document_id INTEGER REFERENCES documents(id), created_at TEXT NOT NULL
);
CREATE INDEX contractor_offers_contractor ON contractor_offers(contractor_id, status);
'''

# V34: co-tenants (medehuurders, e.g. spouses) on one contract, an optional split of the rent, and who paid each payment.
# The contract's tenant stays locked, except for a recorded handover to a co-tenant who is already on the contract.
V34 = '''
CREATE TABLE contract_tenants (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 tenant_id INTEGER NOT NULL REFERENCES tenants(id), share_cents INTEGER, added_by INTEGER REFERENCES users(id), added_at TEXT NOT NULL,
 removed_at TEXT, removed_by INTEGER REFERENCES users(id), removed_reason TEXT, UNIQUE(contract_id, tenant_id)
);
CREATE INDEX contract_tenants_tenant ON contract_tenants(tenant_id);
CREATE VIEW contract_people AS
 SELECT c.id contract_id, c.company_id, c.tenant_id, 1 main FROM contracts c
 UNION ALL SELECT ct.contract_id, ct.company_id, ct.tenant_id, 0 FROM contract_tenants ct WHERE ct.removed_at IS NULL;
ALTER TABLE contracts ADD COLUMN split_mode TEXT NOT NULL DEFAULT '';
ALTER TABLE ledger ADD COLUMN payer_tenant_id INTEGER REFERENCES tenants(id);
ALTER TABLE payment_notices ADD COLUMN tenant_id INTEGER REFERENCES tenants(id);
UPDATE payment_notices SET tenant_id=(SELECT tenant_id FROM contracts WHERE id=payment_notices.contract_id);
CREATE TABLE contract_handovers (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 from_tenant_id INTEGER NOT NULL REFERENCES tenants(id), to_tenant_id INTEGER NOT NULL REFERENCES tenants(id),
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, applied INTEGER NOT NULL DEFAULT 0
);
DROP TRIGGER IF EXISTS contract_identity_locked;
CREATE TRIGGER contract_identity_locked BEFORE UPDATE OF signed_on,company_id,property_id,tenant_id,start_date ON contracts
WHEN NOT ((OLD.status='pending signature' AND NEW.status='active' AND NEW.company_id=OLD.company_id AND NEW.property_id=OLD.property_id AND NEW.tenant_id=OLD.tenant_id AND NEW.start_date=OLD.start_date AND NEW.end_date IS OLD.end_date)
 OR (NEW.signed_on IS OLD.signed_on AND NEW.company_id=OLD.company_id AND NEW.property_id=OLD.property_id AND NEW.start_date=OLD.start_date
     AND EXISTS (SELECT 1 FROM contract_handovers h WHERE h.contract_id=OLD.id AND h.from_tenant_id=OLD.tenant_id AND h.to_tenant_id=NEW.tenant_id AND h.applied=0)))
BEGIN SELECT RAISE(ABORT,'Contract identity is locked'); END;
'''

# V35: co-tenants who sign the tenancy agreement together with the tenant (each in their own portal), and the agreed split
V35 = '''
CREATE TABLE lease_offer_signers (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), offer_id INTEGER NOT NULL REFERENCES lease_offers(id),
 tenant_id INTEGER NOT NULL REFERENCES tenants(id), share_cents INTEGER, signer_name TEXT, signed_at TEXT, signed_ip TEXT, signed_hash TEXT,
 signature BLOB, signature_mode TEXT, form_values TEXT, UNIQUE(offer_id, tenant_id)
);
ALTER TABLE lease_offers ADD COLUMN split_mode TEXT NOT NULL DEFAULT '';
'''

# V40: platform-wide settings the developer can change, such as the software's name (app/brand.py)
# V42: when the person last did something; a session without activity for KREIN_IDLE_MINUTES ends (app/security.py)
V42 = '''
ALTER TABLE sessions ADD COLUMN last_active TEXT;
'''

# V44: tenants send their details through the company website's form (app/website.py); staff enter them as a tenant.
# A tenant's bank account also keeps the bank's name.
V44 = '''
CREATE TABLE tenant_registrations (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','registered','declined')), language TEXT NOT NULL DEFAULT 'nl',
 name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', home_address TEXT NOT NULL DEFAULT '',
 co_name TEXT NOT NULL DEFAULT '', co_email TEXT NOT NULL DEFAULT '', co_phone TEXT NOT NULL DEFAULT '', co_language TEXT NOT NULL DEFAULT 'nl',
 iban TEXT NOT NULL, account_holder TEXT NOT NULL, bank_name TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
 consent_at TEXT NOT NULL, created_at TEXT NOT NULL, handled_by INTEGER REFERENCES users(id), handled_at TEXT, tenant_id INTEGER REFERENCES tenants(id)
);
CREATE INDEX tenant_registrations_company ON tenant_registrations(company_id,status,id);
ALTER TABLE tenant_bank_accounts ADD COLUMN bank_name TEXT NOT NULL DEFAULT '';
'''

# V45: property owners ask for an introduction through the company website (/kennismaking); staff follow up.
V45 = '''
CREATE TABLE owner_enquiries (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','contacted','closed')), language TEXT NOT NULL DEFAULT 'nl',
 name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL, location TEXT NOT NULL,
 property_count TEXT NOT NULL, property_type TEXT NOT NULL, situation TEXT NOT NULL DEFAULT '', services TEXT NOT NULL,
 message TEXT NOT NULL DEFAULT '', source_page TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 consent_at TEXT NOT NULL, created_at TEXT NOT NULL, handled_by INTEGER REFERENCES users(id), handled_at TEXT
);
CREATE INDEX owner_enquiries_company ON owner_enquiries(company_id,status,id);
'''

# V46: a tenant's postal address (Dutch format) when mail should not go to the rented home (app/tenant_address.py)
V46 = '''
ALTER TABLE tenants ADD COLUMN addr_street TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_number TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_addition TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_postcode TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_city TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_country TEXT NOT NULL DEFAULT 'NL';
'''

# V47: a tenant's repair report is a request until staff approve or decline it (review: '' = made by staff, 'pending',
# 'approved', 'declined'); a declined request is closed with the reason in review_note
V47 = '''
ALTER TABLE repairs ADD COLUMN review TEXT NOT NULL DEFAULT '';
ALTER TABLE repairs ADD COLUMN review_note TEXT NOT NULL DEFAULT '';
ALTER TABLE repairs ADD COLUMN reviewed_by INTEGER REFERENCES users(id);
ALTER TABLE repairs ADD COLUMN reviewed_at TEXT;
'''

# V48: automatic sending of the monthly invoices is switched off: the scheduler makes drafts that staff send
V48 = '''
UPDATE companies SET review_invoices=1;
'''

# V49: the day of the month the next month's invoices are made, per company (empty: KREIN_RENT_BILL_DAY, else the 15th)
V49 = '''
ALTER TABLE companies ADD COLUMN bill_day INTEGER;
'''

# V63: the company mailbox (app/mailbox.py): the emails read from it and sent from the platform, each linked to its home,
# tenancy and case when that is known, with the AI's summary and suggestions; and how far the mailbox has been read
# V64: complexes and shared houses (app/buildings.py): a building with several homes (apartments or rooms), each with its own
# tenant, contract and rent; properties.building_id links a home to its building (empty: a home on its own)
V64 = '''
CREATE TABLE buildings (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Complex',
 address TEXT NOT NULL DEFAULT '', postcode TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
);
CREATE INDEX buildings_company ON buildings(company_id);
ALTER TABLE properties ADD COLUMN building_id INTEGER REFERENCES buildings(id);
CREATE INDEX properties_building ON properties(building_id)
'''

# V65: who performs the work (app/trades.py): the trade a work order or recurring maintenance needs (electrician,
# plumber, ...), so the supplier list can be narrowed to the companies of that trade
# V66: completeness of the records (app/completeness.py): a check marked "not needed" for a home, with the reason
# V67: who is responsible for what in a home (app/responsibilities.py), the spare keys of each home, the office hours and
# emergency number of a company (app/policies.py), and the map (app/geo.py): the position of each home and the work area of
# each contractor (a place and a radius in km)
# V68: more files per work order (photos, reports, quotes, invoices): documents.job_id links each file to its work order
# V85: service costs settled at the end of the year (1, an advance) or fixed in the rent (0, all-in): contracts.service_settled
V85 = '''
ALTER TABLE contracts ADD COLUMN service_settled INTEGER NOT NULL DEFAULT 1
'''

# V84: documents of a complex or shared house itself (app/buildings.py): documents.building_id
V84 = '''
ALTER TABLE documents ADD COLUMN building_id INTEGER REFERENCES buildings(id)
'''

# V83: VvE's (owners' associations) of the buildings (app/vve.py), and documents.vve_id for their papers
V83 = '''
CREATE TABLE vves (
 id INTEGER PRIMARY KEY,
 company_id INTEGER NOT NULL REFERENCES companies(id), name TEXT NOT NULL, building_id INTEGER REFERENCES buildings(id),
 address TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', manager TEXT NOT NULL DEFAULT '', manager_contact TEXT NOT NULL DEFAULT '',
 contribution_cents INTEGER, meeting_date TEXT, note TEXT NOT NULL DEFAULT '',
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, archived_at TEXT
);
CREATE INDEX vves_company ON vves(company_id);
ALTER TABLE documents ADD COLUMN vve_id INTEGER REFERENCES vves(id)
'''

# V82: the team's own small tasks (app/team_tasks.py), a board under Maintenance & tasks: To do, In progress, Waiting, Done
V82 = '''
CREATE TABLE team_tasks (
 id INTEGER PRIMARY KEY,
 company_id INTEGER NOT NULL REFERENCES companies(id), title TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'todo' CHECK(status IN ('todo','doing','waiting','done')),
 assignee_id INTEGER REFERENCES users(id), property_id INTEGER REFERENCES properties(id), due_date TEXT,
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT, done_at TEXT
);
CREATE INDEX team_tasks_company ON team_tasks(company_id, status)
'''

# V81: a closed repair keeps who did the work (a contractor, the caretaker, the tenant ...), for the maintenance history
V81 = '''
ALTER TABLE repairs ADD COLUMN completed_by TEXT NOT NULL DEFAULT ''
'''

# V80: when the tenant pays the rent (app/pay_timing.py): 0 = in advance, by the start of the month (the default);
# 1 = at the end of the month, for that same month (some contracts say so)
V80 = '''
ALTER TABLE contracts ADD COLUMN pay_at_end INTEGER NOT NULL DEFAULT 0
'''

# V79: a payment marked by hand (app/manual_paid.py): the day it was received and how it was paid
V79 = '''
ALTER TABLE ledger ADD COLUMN paid_on TEXT;
ALTER TABLE ledger ADD COLUMN method TEXT
'''

# V78: a temporary rent for a home, e.g. during a Huurcommissie case (app/rent_override.py)
V78 = '''
CREATE TABLE rent_overrides (
 id INTEGER PRIMARY KEY,
 company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 starts_on TEXT NOT NULL, ends_on TEXT, basic_cents INTEGER NOT NULL, service_cents INTEGER NOT NULL,
 reason TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX rent_overrides_contract ON rent_overrides(contract_id, starts_on)
'''

# V77: the team's own appointments in the calendar, added by hand (app/appointments.py)
V77 = '''
CREATE TABLE appointments (
 id INTEGER PRIMARY KEY,
 company_id INTEGER NOT NULL REFERENCES companies(id), title TEXT NOT NULL, starts_at TEXT NOT NULL, ends_at TEXT,
 property_id INTEGER REFERENCES properties(id), owner_id INTEGER REFERENCES users(id), location TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX appointments_company_day ON appointments(company_id, starts_at)
'''

# V76: document folders (app/doc_folders.py): folders the office makes and names itself, for the whole company or one home
V76 = '''
CREATE TABLE document_folders (
 id INTEGER PRIMARY KEY,
 company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER REFERENCES properties(id),
 name TEXT NOT NULL, created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
ALTER TABLE documents ADD COLUMN folder_id INTEGER REFERENCES document_folders(id)
'''

# V75: the appointment of a repair on the repair board (Appointment made), a date with an optional time; it shows in the calendar
V75 = '''
ALTER TABLE repairs ADD COLUMN appointment_at TEXT
'''

# V74: the rent history per home and month from the landlord's rent workbook (due and paid), to see missing and short months
V74 = '''
CREATE TABLE rent_workbook_months (
 id INTEGER PRIMARY KEY,
 company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 period TEXT NOT NULL, due_cents INTEGER, paid_cents INTEGER NOT NULL DEFAULT 0, paid_on TEXT,
 UNIQUE(company_id, property_id, period)
)
'''

# V73: the tenant's bank account (IBAN) per home in the starting point; it is also saved to the tenant for the bank matching
V73 = '''
ALTER TABLE rent_baselines ADD COLUMN iban TEXT
'''

# V72: the starting point of the rent administration per home, from the landlord's rent workbook (app/rent_baseline.py):
# the rent expected and the last month paid
V72 = '''
CREATE TABLE rent_baselines (
 id INTEGER PRIMARY KEY,
 company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id), contract_id INTEGER REFERENCES contracts(id),
 source_title TEXT NOT NULL DEFAULT '', expected_cents INTEGER, last_period TEXT, last_paid_on TEXT, last_paid_cents INTEGER,
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(company_id, property_id)
);
'''

# V71: an invoice released without telling the tenant (invoices.quiet): no email, no portal alert and no payment reminders;
# the office follows the payment itself (for example the first month after taking over an administration)
V71 = '''
ALTER TABLE invoices ADD COLUMN quiet INTEGER NOT NULL DEFAULT 0
'''

# V70: the date from which the rent of a contract may go up (set by the landlord per contract); the reminder comes two
# months before it, every year, instead of a reminder on every contract's anniversary
V70 = '''
ALTER TABLE contracts ADD COLUMN increase_from TEXT
'''

V69 = '''
ALTER TABLE inspections ADD COLUMN report TEXT;
ALTER TABLE documents ADD COLUMN inspection_id INTEGER REFERENCES inspections(id);
CREATE INDEX documents_inspection ON documents(inspection_id)
'''

V68 = '''
ALTER TABLE documents ADD COLUMN job_id INTEGER REFERENCES maintenance_jobs(id);
CREATE INDEX documents_job ON documents(job_id);
UPDATE documents SET job_id=(SELECT MIN(j.id) FROM maintenance_jobs j WHERE j.invoice_document_id=documents.id) WHERE id IN (SELECT invoice_document_id FROM maintenance_jobs WHERE invoice_document_id IS NOT NULL)
'''

V67 = '''
CREATE TABLE property_responsibilities (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER REFERENCES properties(id), building_id INTEGER REFERENCES buildings(id),
 subject TEXT NOT NULL, scope TEXT NOT NULL, party TEXT NOT NULL, document_id INTEGER REFERENCES documents(id), clause TEXT NOT NULL DEFAULT '',
 note TEXT NOT NULL DEFAULT '', created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX responsibilities_home ON property_responsibilities(property_id);
CREATE INDEX responsibilities_building ON property_responsibilities(building_id);
CREATE TABLE property_keys (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 label TEXT NOT NULL, copies INTEGER NOT NULL DEFAULT 1, storage TEXT NOT NULL DEFAULT '', holder TEXT NOT NULL DEFAULT '', out_since TEXT,
 note TEXT NOT NULL DEFAULT '', created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX property_keys_home ON property_keys(property_id);
ALTER TABLE companies ADD COLUMN office_hours TEXT NOT NULL DEFAULT 'Monday to Friday, 09:00 to 17:00';
ALTER TABLE companies ADD COLUMN emergency_phone TEXT NOT NULL DEFAULT '';
ALTER TABLE properties ADD COLUMN lat REAL;
ALTER TABLE properties ADD COLUMN lng REAL;
ALTER TABLE properties ADD COLUMN geo_query TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN area_place TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN area_lat REAL;
ALTER TABLE contractors ADD COLUMN area_lng REAL;
ALTER TABLE contractors ADD COLUMN radius_km REAL
'''

V66 = '''
CREATE TABLE completeness_skips (
 company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id), check_key TEXT NOT NULL,
 reason TEXT NOT NULL, created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, PRIMARY KEY(property_id,check_key)
);
CREATE INDEX completeness_skips_company ON completeness_skips(company_id)
'''

V65 = '''
ALTER TABLE maintenance_jobs ADD COLUMN trade TEXT NOT NULL DEFAULT '';
ALTER TABLE maintenance_plans ADD COLUMN trade TEXT NOT NULL DEFAULT '';
ALTER TABLE work_orders ADD COLUMN trade TEXT NOT NULL DEFAULT ''
'''

V63 = '''
CREATE TABLE mail_messages (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), uid INTEGER, uidvalidity TEXT, message_id TEXT NOT NULL, in_reply_to TEXT NOT NULL DEFAULT '',
 refs TEXT NOT NULL DEFAULT '', thread_key TEXT NOT NULL, direction TEXT NOT NULL DEFAULT 'in', from_addr TEXT NOT NULL DEFAULT '', from_name TEXT NOT NULL DEFAULT '',
 to_addrs TEXT NOT NULL DEFAULT '', cc TEXT NOT NULL DEFAULT '', reply_to TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
 sent_at TEXT NOT NULL, property_id INTEGER REFERENCES properties(id), contract_id INTEGER REFERENCES contracts(id), tenant_id INTEGER REFERENCES tenants(id),
 case_id INTEGER REFERENCES property_cases(id), matched_by TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT 'General', summary_en TEXT NOT NULL DEFAULT '',
 summary_nl TEXT NOT NULL DEFAULT '', urgent INTEGER NOT NULL DEFAULT 0, ai TEXT NOT NULL DEFAULT '{}', attachments TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'new',
 handled_by INTEGER REFERENCES users(id), handled_at TEXT, sent_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(company_id,message_id)
);
CREATE INDEX mail_messages_thread ON mail_messages(company_id,thread_key);
CREATE INDEX mail_messages_property ON mail_messages(property_id);
CREATE INDEX mail_messages_status ON mail_messages(company_id,status);
CREATE TABLE mail_state (company_id INTEGER PRIMARY KEY REFERENCES companies(id), uidvalidity TEXT NOT NULL DEFAULT '', last_uid INTEGER NOT NULL DEFAULT 0, checked_at TEXT, error TEXT)
'''

# V62: the calendar (app/agenda.py): each person's private subscription link (only its hash) and email choice, and the
# reminders already sent (7, 3 and 1 days before a date), so each goes out once
V62 = '''
CREATE TABLE calendar_users (
 user_id INTEGER NOT NULL REFERENCES users(id), company_id INTEGER NOT NULL REFERENCES companies(id), feed_hash TEXT UNIQUE, feed_created_at TEXT,
 email_reminders INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(user_id,company_id)
);
CREATE TABLE calendar_reminders (key TEXT PRIMARY KEY, created_at TEXT NOT NULL)
'''

# V61: ongoing cases get a priority and a responsible team member; the statuses become open, in progress, waiting for
# a response and completed, and the categories cover more than the Huurcommissie (app/property_file.py)
V61 = '''
ALTER TABLE property_cases ADD COLUMN priority TEXT NOT NULL DEFAULT 'medium';
ALTER TABLE property_cases ADD COLUMN assignee_id INTEGER REFERENCES users(id);
UPDATE property_cases SET status='completed' WHERE status='closed';
UPDATE property_cases SET status='waiting' WHERE status='hearing';
UPDATE property_cases SET status='in progress' WHERE status='decision';
UPDATE property_cases SET kind='Legal' WHERE kind IN ('Court','Dispute')
'''

# V60: chat questions the tenant repair knowledge base could not answer well (app/repair_help.py), masked, kept 180 days
V60 = '''
CREATE TABLE assistant_gaps (
 id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, audience TEXT NOT NULL, question TEXT NOT NULL, reason TEXT NOT NULL, handled_at TEXT
);
CREATE INDEX assistant_gaps_created ON assistant_gaps(created_at)
'''

# V59: the country of a refused address (app/ip_allowlist.py)
V59 = '''
ALTER TABLE ip_blocks ADD COLUMN country TEXT NOT NULL DEFAULT ''
'''

# V58: the internet addresses allowed for the staff software, and every refused attempt (app/ip_allowlist.py)
V58 = '''
CREATE TABLE ip_allowlist (
 id INTEGER PRIMARY KEY, cidr TEXT NOT NULL UNIQUE, label TEXT NOT NULL DEFAULT '', created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE ip_blocks (
 id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, ip TEXT NOT NULL, portal TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
 user_id INTEGER REFERENCES users(id), reason TEXT NOT NULL
);
CREATE INDEX ip_blocks_created ON ip_blocks(created_at)
'''

# V57: contract types and the indexation percentage per type and year (app/indexation.py)
V57 = '''
ALTER TABLE contracts ADD COLUMN contract_type TEXT NOT NULL DEFAULT '';
CREATE TABLE indexation_rates (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_type TEXT NOT NULL, year INTEGER NOT NULL,
 percent REAL NOT NULL, note TEXT NOT NULL DEFAULT '', updated_by INTEGER REFERENCES users(id), updated_at TEXT NOT NULL,
 UNIQUE(company_id, contract_type, year)
)
'''

# V56: technical management (app/maintenance.py): work orders on a home (also without a tenancy), recurring maintenance,
# the costs of a home with who pays them, and more details of a supplier
V56 = '''
CREATE TABLE maintenance_plans (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 title TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'General', interval_months INTEGER NOT NULL, next_due TEXT NOT NULL, last_done TEXT,
 contractor_id INTEGER REFERENCES contractors(id), note TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1,
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE maintenance_jobs (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 plan_id INTEGER REFERENCES maintenance_plans(id), repair_id INTEGER REFERENCES repairs(id), title TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'General',
 description TEXT NOT NULL DEFAULT '', contractor_id INTEGER REFERENCES contractors(id), scheduled_for TEXT, status TEXT NOT NULL DEFAULT 'open',
 quote_cents INTEGER, final_cents INTEGER, completed_on TEXT, completion_note TEXT NOT NULL DEFAULT '', invoice_document_id INTEGER REFERENCES documents(id),
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE TABLE property_costs (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 incurred_on TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL, amount_cents INTEGER NOT NULL CHECK(amount_cents>0),
 vat_rate INTEGER NOT NULL DEFAULT 21, bill_to TEXT NOT NULL, job_id INTEGER REFERENCES maintenance_jobs(id), document_id INTEGER REFERENCES documents(id),
 status TEXT NOT NULL DEFAULT 'pending', review_note TEXT NOT NULL DEFAULT '', approved_by INTEGER REFERENCES users(id), approved_at TEXT,
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX maintenance_jobs_company ON maintenance_jobs(company_id,status);
CREATE INDEX maintenance_plans_company ON maintenance_plans(company_id,next_due);
CREATE INDEX property_costs_company ON property_costs(company_id,property_id);
ALTER TABLE contractors ADD COLUMN contact_person TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN address TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN kvk TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN vat_number TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN iban TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN hourly_rate_cents INTEGER;
ALTER TABLE contractors ADD COLUMN notes TEXT NOT NULL DEFAULT ''
'''

# V55: ongoing cases per home (Huurcommissie and similar), with their documents (app/property_file.py)
V55 = '''
CREATE TABLE property_cases (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 contract_id INTEGER REFERENCES contracts(id), subject TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Huurcommissie', started_on TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'open', next_deadline TEXT, deadline_note TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL, updated_by INTEGER REFERENCES users(id), updated_at TEXT, closed_at TEXT
);
ALTER TABLE documents ADD COLUMN case_id INTEGER REFERENCES property_cases(id);
'''

# V54: year-end settlement letters for utilities in the rent (app/utility_statements.py), and settlement results that wait
# for the tenancy's next invoice, where they become an extra line
V54 = '''
CREATE TABLE invoice_adjustments (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), contract_id INTEGER NOT NULL REFERENCES contracts(id),
 description TEXT NOT NULL, amount_cents INTEGER NOT NULL, source TEXT NOT NULL DEFAULT '', source_id INTEGER, invoice_id INTEGER REFERENCES invoices(id),
 created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE utility_statements (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 contract_id INTEGER NOT NULL REFERENCES contracts(id), year INTEGER NOT NULL, months INTEGER NOT NULL, lines TEXT NOT NULL, total_cents INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'draft', document_id INTEGER REFERENCES documents(id), created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL,
 approved_by INTEGER REFERENCES users(id), approved_at TEXT, sent_at TEXT, UNIQUE(property_id, contract_id, year)
);
'''

# V53: property page, step 2: the current energy label (issue and expiry date, certificate), and per home the utilities
# (gas, electricity, water: who arranges them, the monthly advance in the rent, supplier, meter/EAN) with a yearly settlement
V53 = '''
ALTER TABLE properties ADD COLUMN energy_label_issued TEXT;
ALTER TABLE properties ADD COLUMN energy_label_expires TEXT;
ALTER TABLE properties ADD COLUMN energy_label_doc_id INTEGER REFERENCES documents(id);
CREATE TABLE property_utilities (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 kind TEXT NOT NULL, tenant_arranges INTEGER NOT NULL DEFAULT 1, advance_cents INTEGER, supplier TEXT NOT NULL DEFAULT '',
 meter_number TEXT NOT NULL DEFAULT '', updated_by INTEGER REFERENCES users(id), updated_at TEXT NOT NULL, UNIQUE(property_id, kind)
);
CREATE TABLE utility_settlements (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), property_id INTEGER NOT NULL REFERENCES properties(id),
 kind TEXT NOT NULL, year INTEGER NOT NULL, settled INTEGER NOT NULL DEFAULT 0, settled_on TEXT, amount_cents INTEGER, note TEXT NOT NULL DEFAULT '',
 updated_by INTEGER REFERENCES users(id), updated_at TEXT NOT NULL, UNIQUE(property_id, kind, year)
);
'''

# V52: the property page (app/property_file.py): an internal note per home, and documents filed on the home itself
V52 = '''
ALTER TABLE properties ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE properties ADD COLUMN note_updated_at TEXT;
ALTER TABLE properties ADD COLUMN note_updated_by INTEGER REFERENCES users(id);
ALTER TABLE documents ADD COLUMN property_id INTEGER REFERENCES properties(id);
'''

# V51: payment history from before Krein (app/payment_history.py): months paid before the software was used, no invoice
V51 = '''
CREATE TABLE payment_history (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), tenant_id INTEGER NOT NULL REFERENCES tenants(id),
 period TEXT NOT NULL, due_cents INTEGER, paid_cents INTEGER NOT NULL DEFAULT 0, paid_on TEXT, method TEXT NOT NULL DEFAULT 'Bank transfer',
 note TEXT NOT NULL DEFAULT '', bank_line_id INTEGER UNIQUE REFERENCES bank_lines(id), created_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX payment_history_tenant ON payment_history(tenant_id, period);
'''

# V50: the address of a tenant is the home they rent: tenants.home_property_id links it to Properties. The tenants added
# before are linked once (app/tenant_address.py link_all_homes), adding the homes that are not in Properties yet.

# V43: the developer may delete a tenant permanently (app/developer.py). The financial records still refuse every delete,
# except inside that one transaction (a row in record_deletion); changing them stays impossible.
V43 = '''
CREATE TABLE record_deletion (active INTEGER NOT NULL);
DROP TRIGGER IF EXISTS ledger_no_delete;
CREATE TRIGGER ledger_no_delete BEFORE DELETE ON ledger WHEN NOT EXISTS (SELECT 1 FROM record_deletion) BEGIN SELECT RAISE(ABORT,'Ledger entries are immutable'); END;
DROP TRIGGER IF EXISTS invoice_no_delete;
CREATE TRIGGER invoice_no_delete BEFORE DELETE ON invoices WHEN NOT EXISTS (SELECT 1 FROM record_deletion) BEGIN SELECT RAISE(ABORT,'Issued invoices are immutable'); END;
DROP TRIGGER IF EXISTS rent_no_delete;
CREATE TRIGGER rent_no_delete BEFORE DELETE ON rent_versions WHEN NOT EXISTS (SELECT 1 FROM record_deletion) BEGIN SELECT RAISE(ABORT,'Rent history is immutable'); END;
DROP TRIGGER IF EXISTS portal_message_no_delete;
CREATE TRIGGER portal_message_no_delete BEFORE DELETE ON portal_messages WHEN NOT EXISTS (SELECT 1 FROM record_deletion) BEGIN SELECT RAISE(ABORT,'Messages are immutable'); END;
DROP TRIGGER IF EXISTS repair_update_no_delete;
CREATE TRIGGER repair_update_no_delete BEFORE DELETE ON repair_updates WHEN NOT EXISTS (SELECT 1 FROM record_deletion) BEGIN SELECT RAISE(ABORT,'Repair updates are immutable'); END;
DROP TRIGGER IF EXISTS credit_note_no_delete;
CREATE TRIGGER credit_note_no_delete BEFORE DELETE ON credit_notes WHEN NOT EXISTS (SELECT 1 FROM record_deletion) BEGIN SELECT RAISE(ABORT,'Credit notes are immutable'); END;
DROP TRIGGER IF EXISTS invoice_revision_no_delete;
CREATE TRIGGER invoice_revision_no_delete BEFORE DELETE ON invoice_revisions WHEN NOT EXISTS (SELECT 1 FROM record_deletion) BEGIN SELECT RAISE(ABORT,'Invoice revisions are immutable'); END;
'''

# V41: a pending invitation keeps its link (cleared once it is used or replaced) and whether it was emailed (app/portals.py)
V41 = '''
ALTER TABLE account_invitations ADD COLUMN token TEXT;
ALTER TABLE account_invitations ADD COLUMN email_status TEXT;
ALTER TABLE account_invitations ADD COLUMN email_error TEXT;
ALTER TABLE account_invitations ADD COLUMN emailed_at TEXT;
'''

V40 = '''
CREATE TABLE platform_settings (
 key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_by INTEGER REFERENCES users(id), updated_at TEXT NOT NULL
);
'''

# V39: the Developer's access matrix: a feature switched off for a role (no row = switched on, as before) (app/access.py)
V39 = '''
CREATE TABLE role_access (
 feature TEXT NOT NULL, role TEXT NOT NULL, allowed INTEGER NOT NULL DEFAULT 1, updated_by INTEGER REFERENCES users(id), updated_at TEXT NOT NULL,
 PRIMARY KEY(feature, role)
);
'''

# V38: the automatic bank connection (Ponto, read-only): the company's permission and the accounts it covers (app/ponto.py)
V38 = '''
CREATE TABLE bank_connections (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id), provider TEXT NOT NULL DEFAULT 'ponto',
 status TEXT NOT NULL CHECK(status IN ('pending','connected','expired','revoked','replaced')), oauth_state TEXT, code_verifier TEXT,
 access_token TEXT, refresh_token TEXT, access_expires_at TEXT, connected_by INTEGER REFERENCES users(id), connected_at TEXT,
 last_sync_at TEXT, last_error TEXT, reminded_at TEXT, created_at TEXT NOT NULL
);
CREATE INDEX bank_connections_company ON bank_connections(company_id,status);
CREATE TABLE bank_connection_accounts (
 id INTEGER PRIMARY KEY, connection_id INTEGER NOT NULL REFERENCES bank_connections(id), company_id INTEGER NOT NULL REFERENCES companies(id),
 ponto_id TEXT NOT NULL, iban TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '', holder TEXT NOT NULL DEFAULT '', authorization_expires_at TEXT,
 last_synced_at TEXT, enabled INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, UNIQUE(connection_id, ponto_id)
);
'''

# V37: invoice and reminder emails go to every person on the contract separately (one job per recipient), each with their own part
V37 = '''
ALTER TABLE outbound_email_jobs RENAME TO outbound_email_jobs_v36;
CREATE TABLE outbound_email_jobs (
 id INTEGER PRIMARY KEY, company_id INTEGER NOT NULL REFERENCES companies(id),
 contract_id INTEGER NOT NULL REFERENCES contracts(id), invoice_id INTEGER NOT NULL REFERENCES invoices(id),
 kind TEXT NOT NULL CHECK(kind IN ('invoice_issued','overdue_friendly','overdue_followup')),
 recipient TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sending','sent','failed','cancelled')),
 attempts INTEGER NOT NULL DEFAULT 0, next_attempt_at TEXT NOT NULL, last_error TEXT,
 created_at TEXT NOT NULL, sent_at TEXT, tenant_id INTEGER REFERENCES tenants(id), UNIQUE(invoice_id,kind,recipient)
);
INSERT INTO outbound_email_jobs(id,company_id,contract_id,invoice_id,kind,recipient,status,attempts,next_attempt_at,last_error,created_at,sent_at)
 SELECT id,company_id,contract_id,invoice_id,kind,recipient,status,attempts,next_attempt_at,last_error,created_at,sent_at FROM outbound_email_jobs_v36;
DROP TABLE outbound_email_jobs_v36;
CREATE INDEX outbound_email_queue ON outbound_email_jobs(status,next_attempt_at,id);
CREATE INDEX outbound_email_company ON outbound_email_jobs(company_id,invoice_id,id);
UPDATE outbound_email_jobs SET tenant_id=(SELECT tenant_id FROM contracts WHERE id=outbound_email_jobs.contract_id);
INSERT OR IGNORE INTO outbound_email_jobs(company_id,contract_id,invoice_id,kind,recipient,status,attempts,next_attempt_at,created_at,tenant_id)
 SELECT j.company_id,j.contract_id,j.invoice_id,j.kind,t.email,'queued',0,j.next_attempt_at,j.created_at,t.id FROM outbound_email_jobs j
 JOIN contract_tenants ct ON ct.contract_id=j.contract_id AND ct.removed_at IS NULL JOIN tenants t ON t.id=ct.tenant_id
 WHERE j.status IN ('queued','sending') AND t.archived_at IS NULL AND t.email LIKE '%_@_%';
'''

# V36: a partner or spouse added together with the tenant (before there is a contract): the household they rent as
V36 = '''
ALTER TABLE tenants ADD COLUMN co_of INTEGER REFERENCES tenants(id);
CREATE INDEX tenants_co_of ON tenants(co_of);
'''


# PostgreSQL (DATABASE_URL): app/schema_postgres.sql already contains every migration up to POSTGRES_BASELINE. A later
# migration is added twice: as V43 (and so on) above for SQLite, and here in PostgreSQL syntax under the same number.
POSTGRES_BASELINE = 42
POSTGRES = {
    43: '''
CREATE TABLE record_deletion (active BIGINT NOT NULL);
CREATE FUNCTION krein_refuse_unless_deletion() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' AND EXISTS (SELECT 1 FROM record_deletion) THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION '%', TG_ARGV[0] USING ERRCODE = '23000';
END $$;
CREATE OR REPLACE TRIGGER ledger_no_change BEFORE UPDATE OR DELETE ON ledger FOR EACH ROW EXECUTE FUNCTION krein_refuse_unless_deletion('Ledger entries are immutable');
CREATE OR REPLACE TRIGGER invoice_no_delete BEFORE DELETE ON invoices FOR EACH ROW EXECUTE FUNCTION krein_refuse_unless_deletion('Issued invoices are immutable');
CREATE OR REPLACE TRIGGER rent_no_change BEFORE UPDATE OR DELETE ON rent_versions FOR EACH ROW EXECUTE FUNCTION krein_refuse_unless_deletion('Rent history is immutable');
CREATE OR REPLACE TRIGGER portal_message_no_delete BEFORE DELETE ON portal_messages FOR EACH ROW EXECUTE FUNCTION krein_refuse_unless_deletion('Messages are immutable');
CREATE OR REPLACE TRIGGER repair_update_no_delete BEFORE DELETE ON repair_updates FOR EACH ROW EXECUTE FUNCTION krein_refuse_unless_deletion('Repair updates are immutable');
CREATE OR REPLACE TRIGGER credit_note_no_delete BEFORE DELETE ON credit_notes FOR EACH ROW EXECUTE FUNCTION krein_refuse_unless_deletion('Credit notes are immutable');
CREATE OR REPLACE TRIGGER invoice_revision_no_change BEFORE UPDATE OR DELETE ON invoice_revisions FOR EACH ROW EXECUTE FUNCTION krein_refuse_unless_deletion('Invoice revisions are immutable');
''',
    44: '''
CREATE TABLE tenant_registrations (
 id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id),
 status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','registered','declined')), language TEXT NOT NULL DEFAULT 'nl',
 name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL DEFAULT '', home_address TEXT NOT NULL DEFAULT '',
 co_name TEXT NOT NULL DEFAULT '', co_email TEXT NOT NULL DEFAULT '', co_phone TEXT NOT NULL DEFAULT '', co_language TEXT NOT NULL DEFAULT 'nl',
 iban TEXT NOT NULL, account_holder TEXT NOT NULL, bank_name TEXT NOT NULL, message TEXT NOT NULL DEFAULT '',
 consent_at TEXT NOT NULL, created_at TEXT NOT NULL, handled_by BIGINT REFERENCES users(id), handled_at TEXT, tenant_id BIGINT REFERENCES tenants(id)
);
CREATE INDEX tenant_registrations_company ON tenant_registrations(company_id,status,id);
ALTER TABLE tenant_bank_accounts ADD COLUMN bank_name TEXT NOT NULL DEFAULT '';
''',
    45: '''
CREATE TABLE owner_enquiries (
 id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id),
 status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','contacted','closed')), language TEXT NOT NULL DEFAULT 'nl',
 name TEXT NOT NULL, email TEXT NOT NULL, phone TEXT NOT NULL, location TEXT NOT NULL,
 property_count TEXT NOT NULL, property_type TEXT NOT NULL, situation TEXT NOT NULL DEFAULT '', services TEXT NOT NULL,
 message TEXT NOT NULL DEFAULT '', source_page TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 consent_at TEXT NOT NULL, created_at TEXT NOT NULL, handled_by BIGINT REFERENCES users(id), handled_at TEXT
);
CREATE INDEX owner_enquiries_company ON owner_enquiries(company_id,status,id);
''',
    46: '''
ALTER TABLE tenants ADD COLUMN addr_street TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_number TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_addition TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_postcode TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_city TEXT NOT NULL DEFAULT '';
ALTER TABLE tenants ADD COLUMN addr_country TEXT NOT NULL DEFAULT 'NL';
''',
    47: '''
ALTER TABLE repairs ADD COLUMN review TEXT NOT NULL DEFAULT '';
ALTER TABLE repairs ADD COLUMN review_note TEXT NOT NULL DEFAULT '';
ALTER TABLE repairs ADD COLUMN reviewed_by BIGINT REFERENCES users(id);
ALTER TABLE repairs ADD COLUMN reviewed_at TEXT;
''',
    48: '''
UPDATE companies SET review_invoices=1;
''',
    49: '''
ALTER TABLE companies ADD COLUMN bill_day BIGINT;
''',
    50: '''
ALTER TABLE tenants ADD COLUMN home_property_id BIGINT REFERENCES properties(id);
''',
    59: '''
ALTER TABLE ip_blocks ADD COLUMN country TEXT NOT NULL DEFAULT ''
''',
    64: '''
CREATE TABLE buildings (
 id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), name TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Complex',
 address TEXT NOT NULL DEFAULT '', postcode TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
);
CREATE INDEX buildings_company ON buildings(company_id);
ALTER TABLE properties ADD COLUMN building_id BIGINT REFERENCES buildings(id);
CREATE INDEX properties_building ON properties(building_id);
''',
    65: '''
ALTER TABLE maintenance_jobs ADD COLUMN trade TEXT NOT NULL DEFAULT '';
ALTER TABLE maintenance_plans ADD COLUMN trade TEXT NOT NULL DEFAULT '';
ALTER TABLE work_orders ADD COLUMN trade TEXT NOT NULL DEFAULT '';
''',
    66: '''
CREATE TABLE completeness_skips (
 company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id), check_key TEXT NOT NULL,
 reason TEXT NOT NULL, created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, PRIMARY KEY(property_id,check_key)
);
CREATE INDEX completeness_skips_company ON completeness_skips(company_id);
''',
    67: '''
CREATE TABLE property_responsibilities (
 id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT REFERENCES properties(id), building_id BIGINT REFERENCES buildings(id),
 subject TEXT NOT NULL, scope TEXT NOT NULL, party TEXT NOT NULL, document_id BIGINT REFERENCES documents(id), clause TEXT NOT NULL DEFAULT '',
 note TEXT NOT NULL DEFAULT '', created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX responsibilities_home ON property_responsibilities(property_id);
CREATE INDEX responsibilities_building ON property_responsibilities(building_id);
CREATE TABLE property_keys (
 id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 label TEXT NOT NULL, copies BIGINT NOT NULL DEFAULT 1, storage TEXT NOT NULL DEFAULT '', holder TEXT NOT NULL DEFAULT '', out_since TEXT,
 note TEXT NOT NULL DEFAULT '', created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX property_keys_home ON property_keys(property_id);
ALTER TABLE companies ADD COLUMN office_hours TEXT NOT NULL DEFAULT 'Monday to Friday, 09:00 to 17:00';
ALTER TABLE companies ADD COLUMN emergency_phone TEXT NOT NULL DEFAULT '';
ALTER TABLE properties ADD COLUMN lat DOUBLE PRECISION;
ALTER TABLE properties ADD COLUMN lng DOUBLE PRECISION;
ALTER TABLE properties ADD COLUMN geo_query TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN area_place TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN area_lat DOUBLE PRECISION;
ALTER TABLE contractors ADD COLUMN area_lng DOUBLE PRECISION;
ALTER TABLE contractors ADD COLUMN radius_km DOUBLE PRECISION;
''',
    63: '''
CREATE TABLE mail_messages (
 id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), uid BIGINT, uidvalidity TEXT, message_id TEXT NOT NULL, in_reply_to TEXT NOT NULL DEFAULT '',
 refs TEXT NOT NULL DEFAULT '', thread_key TEXT NOT NULL, direction TEXT NOT NULL DEFAULT 'in', from_addr TEXT NOT NULL DEFAULT '', from_name TEXT NOT NULL DEFAULT '',
 to_addrs TEXT NOT NULL DEFAULT '', cc TEXT NOT NULL DEFAULT '', reply_to TEXT NOT NULL DEFAULT '', subject TEXT NOT NULL DEFAULT '', body TEXT NOT NULL DEFAULT '',
 sent_at TEXT NOT NULL, property_id BIGINT REFERENCES properties(id), contract_id BIGINT REFERENCES contracts(id), tenant_id BIGINT REFERENCES tenants(id),
 case_id BIGINT REFERENCES property_cases(id), matched_by TEXT NOT NULL DEFAULT '', category TEXT NOT NULL DEFAULT 'General', summary_en TEXT NOT NULL DEFAULT '',
 summary_nl TEXT NOT NULL DEFAULT '', urgent BIGINT NOT NULL DEFAULT 0, ai TEXT NOT NULL DEFAULT '{}', attachments TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'new',
 handled_by BIGINT REFERENCES users(id), handled_at TEXT, sent_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(company_id,message_id)
);
CREATE INDEX mail_messages_thread ON mail_messages(company_id,thread_key);
CREATE INDEX mail_messages_property ON mail_messages(property_id);
CREATE INDEX mail_messages_status ON mail_messages(company_id,status);
CREATE TABLE mail_state (company_id BIGINT PRIMARY KEY REFERENCES companies(id), uidvalidity TEXT NOT NULL DEFAULT '', last_uid BIGINT NOT NULL DEFAULT 0, checked_at TEXT, error TEXT);
''',
    62: '''
CREATE TABLE calendar_users (
 user_id BIGINT NOT NULL REFERENCES users(id), company_id BIGINT NOT NULL REFERENCES companies(id), feed_hash TEXT UNIQUE, feed_created_at TEXT,
 email_reminders BIGINT NOT NULL DEFAULT 1, PRIMARY KEY(user_id,company_id)
);
CREATE TABLE calendar_reminders (key TEXT PRIMARY KEY, created_at TEXT NOT NULL);
''',
    61: '''
ALTER TABLE property_cases ADD COLUMN priority TEXT NOT NULL DEFAULT 'medium';
ALTER TABLE property_cases ADD COLUMN assignee_id BIGINT REFERENCES users(id);
UPDATE property_cases SET status='completed' WHERE status='closed';
UPDATE property_cases SET status='waiting' WHERE status='hearing';
UPDATE property_cases SET status='in progress' WHERE status='decision';
UPDATE property_cases SET kind='Legal' WHERE kind IN ('Court','Dispute');
''',
    60: '''
CREATE TABLE assistant_gaps (
 id BIGSERIAL PRIMARY KEY, created_at TEXT NOT NULL, audience TEXT NOT NULL, question TEXT NOT NULL, reason TEXT NOT NULL, handled_at TEXT
);
CREATE INDEX assistant_gaps_created ON assistant_gaps(created_at);
''',
    58: '''
CREATE TABLE ip_allowlist (
 id BIGSERIAL PRIMARY KEY, cidr TEXT NOT NULL UNIQUE, label TEXT NOT NULL DEFAULT '', created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE ip_blocks (
 id BIGSERIAL PRIMARY KEY, created_at TEXT NOT NULL, ip TEXT NOT NULL, portal TEXT NOT NULL, email TEXT NOT NULL DEFAULT '',
 user_id BIGINT REFERENCES users(id), reason TEXT NOT NULL
);
CREATE INDEX ip_blocks_created ON ip_blocks(created_at)
''',
    57: '''
ALTER TABLE contracts ADD COLUMN contract_type TEXT NOT NULL DEFAULT '';
CREATE TABLE indexation_rates (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), contract_type TEXT NOT NULL, year BIGINT NOT NULL,
 percent DOUBLE PRECISION NOT NULL, note TEXT NOT NULL DEFAULT '', updated_by BIGINT REFERENCES users(id), updated_at TEXT NOT NULL,
 UNIQUE(company_id, contract_type, year)
)
''',
    56: '''
CREATE TABLE maintenance_plans (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 title TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'General', interval_months BIGINT NOT NULL, next_due TEXT NOT NULL, last_done TEXT,
 contractor_id BIGINT REFERENCES contractors(id), note TEXT NOT NULL DEFAULT '', active BIGINT NOT NULL DEFAULT 1,
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE maintenance_jobs (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 plan_id BIGINT REFERENCES maintenance_plans(id), repair_id BIGINT REFERENCES repairs(id), title TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'General',
 description TEXT NOT NULL DEFAULT '', contractor_id BIGINT REFERENCES contractors(id), scheduled_for TEXT, status TEXT NOT NULL DEFAULT 'open',
 quote_cents BIGINT, final_cents BIGINT, completed_on TEXT, completion_note TEXT NOT NULL DEFAULT '', invoice_document_id BIGINT REFERENCES documents(id),
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE TABLE property_costs (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 incurred_on TEXT NOT NULL, category TEXT NOT NULL, description TEXT NOT NULL, amount_cents BIGINT NOT NULL CHECK(amount_cents>0),
 vat_rate BIGINT NOT NULL DEFAULT 21, bill_to TEXT NOT NULL, job_id BIGINT REFERENCES maintenance_jobs(id), document_id BIGINT REFERENCES documents(id),
 status TEXT NOT NULL DEFAULT 'pending', review_note TEXT NOT NULL DEFAULT '', approved_by BIGINT REFERENCES users(id), approved_at TEXT,
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX maintenance_jobs_company ON maintenance_jobs(company_id,status);
CREATE INDEX maintenance_plans_company ON maintenance_plans(company_id,next_due);
CREATE INDEX property_costs_company ON property_costs(company_id,property_id);
ALTER TABLE contractors ADD COLUMN contact_person TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN address TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN kvk TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN vat_number TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN iban TEXT NOT NULL DEFAULT '';
ALTER TABLE contractors ADD COLUMN hourly_rate_cents BIGINT;
ALTER TABLE contractors ADD COLUMN notes TEXT NOT NULL DEFAULT ''
''',
    55: '''
CREATE TABLE property_cases (
 id BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 contract_id BIGINT REFERENCES contracts(id), subject TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'Huurcommissie', started_on TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'open', next_deadline TEXT, deadline_note TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, updated_by BIGINT REFERENCES users(id), updated_at TEXT, closed_at TEXT
);
ALTER TABLE documents ADD COLUMN case_id BIGINT REFERENCES property_cases(id);
''',
    54: '''
CREATE TABLE invoice_adjustments (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), contract_id BIGINT NOT NULL REFERENCES contracts(id),
 description TEXT NOT NULL, amount_cents BIGINT NOT NULL, source TEXT NOT NULL DEFAULT '', source_id BIGINT, invoice_id BIGINT REFERENCES invoices(id),
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE TABLE utility_statements (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 contract_id BIGINT NOT NULL REFERENCES contracts(id), year BIGINT NOT NULL, months BIGINT NOT NULL, lines TEXT NOT NULL, total_cents BIGINT NOT NULL,
 status TEXT NOT NULL DEFAULT 'draft', document_id BIGINT REFERENCES documents(id), created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL,
 approved_by BIGINT REFERENCES users(id), approved_at TEXT, sent_at TEXT, UNIQUE(property_id, contract_id, year)
);
''',
    53: '''
ALTER TABLE properties ADD COLUMN energy_label_issued TEXT;
ALTER TABLE properties ADD COLUMN energy_label_expires TEXT;
ALTER TABLE properties ADD COLUMN energy_label_doc_id BIGINT REFERENCES documents(id);
CREATE TABLE property_utilities (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 kind TEXT NOT NULL, tenant_arranges BIGINT NOT NULL DEFAULT 1, advance_cents BIGINT, supplier TEXT NOT NULL DEFAULT '',
 meter_number TEXT NOT NULL DEFAULT '', updated_by BIGINT REFERENCES users(id), updated_at TEXT NOT NULL, UNIQUE(property_id, kind)
);
CREATE TABLE utility_settlements (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 kind TEXT NOT NULL, year BIGINT NOT NULL, settled BIGINT NOT NULL DEFAULT 0, settled_on TEXT, amount_cents BIGINT, note TEXT NOT NULL DEFAULT '',
 updated_by BIGINT REFERENCES users(id), updated_at TEXT NOT NULL, UNIQUE(property_id, kind, year)
);
''',
    52: '''
ALTER TABLE properties ADD COLUMN note TEXT NOT NULL DEFAULT '';
ALTER TABLE properties ADD COLUMN note_updated_at TEXT;
ALTER TABLE properties ADD COLUMN note_updated_by BIGINT REFERENCES users(id);
ALTER TABLE documents ADD COLUMN property_id BIGINT REFERENCES properties(id);
''',
    51: '''
CREATE TABLE payment_history (
 id BIGSERIAL PRIMARY KEY, company_id BIGINT NOT NULL REFERENCES companies(id), tenant_id BIGINT NOT NULL REFERENCES tenants(id),
 period TEXT NOT NULL, due_cents BIGINT, paid_cents BIGINT NOT NULL DEFAULT 0, paid_on TEXT, method TEXT NOT NULL DEFAULT 'Bank transfer',
 note TEXT NOT NULL DEFAULT '', bank_line_id BIGINT UNIQUE REFERENCES bank_lines(id), created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL
);
CREATE INDEX payment_history_tenant ON payment_history(tenant_id, period);
''',
    68: '''
ALTER TABLE documents ADD COLUMN job_id BIGINT REFERENCES maintenance_jobs(id);
CREATE INDEX documents_job ON documents(job_id);
UPDATE documents SET job_id=(SELECT MIN(j.id) FROM maintenance_jobs j WHERE j.invoice_document_id=documents.id) WHERE id IN (SELECT invoice_document_id FROM maintenance_jobs WHERE invoice_document_id IS NOT NULL);
''',
    69: '''
ALTER TABLE inspections ADD COLUMN report TEXT;
ALTER TABLE documents ADD COLUMN inspection_id BIGINT REFERENCES inspections(id);
CREATE INDEX documents_inspection ON documents(inspection_id);
''',
    70: '''
ALTER TABLE contracts ADD COLUMN increase_from TEXT;
''',
    71: '''
ALTER TABLE invoices ADD COLUMN quiet INTEGER NOT NULL DEFAULT 0;
''',
    73: '''
ALTER TABLE rent_baselines ADD COLUMN iban TEXT;
''',
    79: '''
ALTER TABLE ledger ADD COLUMN paid_on TEXT;
ALTER TABLE ledger ADD COLUMN method TEXT;
''',
    80: '''
ALTER TABLE contracts ADD COLUMN pay_at_end INTEGER NOT NULL DEFAULT 0;
''',
    81: '''
ALTER TABLE repairs ADD COLUMN completed_by TEXT NOT NULL DEFAULT '';
''',
    83: '''
CREATE TABLE vves (
 id BIGSERIAL PRIMARY KEY,
 company_id BIGINT NOT NULL REFERENCES companies(id), name TEXT NOT NULL, building_id BIGINT REFERENCES buildings(id),
 address TEXT NOT NULL DEFAULT '', city TEXT NOT NULL DEFAULT '', manager TEXT NOT NULL DEFAULT '', manager_contact TEXT NOT NULL DEFAULT '',
 contribution_cents BIGINT, meeting_date TEXT, note TEXT NOT NULL DEFAULT '',
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, archived_at TEXT
);
CREATE INDEX vves_company ON vves(company_id);
ALTER TABLE documents ADD COLUMN vve_id BIGINT REFERENCES vves(id);
''',
    84: '''
ALTER TABLE documents ADD COLUMN building_id BIGINT REFERENCES buildings(id);
''',
    85: '''
ALTER TABLE contracts ADD COLUMN service_settled INTEGER NOT NULL DEFAULT 1;
''',
    82: '''
CREATE TABLE team_tasks (
 id BIGSERIAL PRIMARY KEY,
 company_id BIGINT NOT NULL REFERENCES companies(id), title TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL DEFAULT 'todo' CHECK(status IN ('todo','doing','waiting','done')),
 assignee_id BIGINT REFERENCES users(id), property_id BIGINT REFERENCES properties(id), due_date TEXT,
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT, done_at TEXT
);
CREATE INDEX team_tasks_company ON team_tasks(company_id, status);
''',
    78: '''
CREATE TABLE rent_overrides (
 id BIGSERIAL PRIMARY KEY,
 company_id BIGINT NOT NULL REFERENCES companies(id), contract_id BIGINT NOT NULL REFERENCES contracts(id),
 starts_on TEXT NOT NULL, ends_on TEXT, basic_cents BIGINT NOT NULL, service_cents BIGINT NOT NULL,
 reason TEXT NOT NULL, note TEXT NOT NULL DEFAULT '', created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX rent_overrides_contract ON rent_overrides(contract_id, starts_on);
''',
    77: '''
CREATE TABLE appointments (
 id BIGSERIAL PRIMARY KEY,
 company_id BIGINT NOT NULL REFERENCES companies(id), title TEXT NOT NULL, starts_at TEXT NOT NULL, ends_at TEXT,
 property_id BIGINT REFERENCES properties(id), owner_id BIGINT REFERENCES users(id), location TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, updated_at TEXT
);
CREATE INDEX appointments_company_day ON appointments(company_id, starts_at);
''',
    76: '''
CREATE TABLE document_folders (
 id BIGSERIAL PRIMARY KEY,
 company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT REFERENCES properties(id),
 name TEXT NOT NULL, created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL
);
ALTER TABLE documents ADD COLUMN folder_id BIGINT REFERENCES document_folders(id);
''',
    75: '''
ALTER TABLE repairs ADD COLUMN appointment_at TEXT;
''',
    74: '''
CREATE TABLE rent_workbook_months (
 id BIGSERIAL PRIMARY KEY,
 company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id),
 period TEXT NOT NULL, due_cents BIGINT, paid_cents BIGINT NOT NULL DEFAULT 0, paid_on TEXT,
 UNIQUE(company_id, property_id, period)
);
''',
    72: '''
CREATE TABLE rent_baselines (
 id BIGSERIAL PRIMARY KEY,
 company_id BIGINT NOT NULL REFERENCES companies(id), property_id BIGINT NOT NULL REFERENCES properties(id), contract_id BIGINT REFERENCES contracts(id),
 source_title TEXT NOT NULL DEFAULT '', expected_cents BIGINT, last_period TEXT, last_paid_on TEXT, last_paid_cents BIGINT,
 created_by BIGINT REFERENCES users(id), created_at TEXT NOT NULL, UNIQUE(company_id, property_id)
);
''',
}


def migrate_postgres(conn):
    from .db import now
    conn.execute('BEGIN IMMEDIATE')
    done = {r[0] for r in conn.execute('SELECT version FROM schema_migrations')}
    for version in sorted(POSTGRES):
        if version not in done:
            conn.executescript(POSTGRES[version])
            if version == 50:
                from .tenant_address import link_all_homes
                link_all_homes(conn)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (version, now()))
    conn.commit()
    from .pg import forget_tables
    forget_tables()   # new tables and columns: read the table facts again (ids returned by INSERT)


def migrate(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)')
    # Execute each statement (including multi-line triggers) inside one transaction.
    import sqlite3
    from .db import now
    conn.execute('BEGIN IMMEDIATE')
    try:
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=2').fetchone():
            statement = ''
            for line in V2.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (2, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=3').fetchone():
            statement = ''
            for line in V3.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (3, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=4').fetchone():
            statement = ''
            for line in V4.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (4, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=5').fetchone():
            statement = ''
            for line in V5.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (5, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=6').fetchone():
            statement = ''
            for line in V6.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (6, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=7').fetchone():
            statement = ''
            for line in V7.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (7, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=8').fetchone():
            statement = ''
            for line in V8.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (8, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=9').fetchone():
            statement = ''
            for line in V9.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (9, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=10').fetchone():
            statement = ''
            for line in V10.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (10, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=11').fetchone():
            statement = ''
            for line in V11.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (11, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=12').fetchone():
            statement = ''
            for line in V12.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (12, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=13').fetchone():
            statement = ''
            for line in V13.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (13, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=14').fetchone():
            statement = ''
            for line in V14.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (14, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=15').fetchone():
            statement = ''
            for line in V15.splitlines():
                statement += line + '\n'
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (15, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=16').fetchone():
            statement = ''
            for line in V16.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (16, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=17').fetchone():
            statement = ''
            for line in V17.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (17, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=18').fetchone():
            statement = ''
            for line in V18.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (18, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=19').fetchone():
            statement = ''
            for line in V19.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (19, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=20').fetchone():
            statement = ''
            for line in V20.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (20, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=21').fetchone():
            statement = ''
            for line in V21.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (21, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=22').fetchone():
            statement = ''
            for line in V22.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (22, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=23').fetchone():
            statement = ''
            for line in V23.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (23, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=24').fetchone():
            statement = ''
            for line in V24.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (24, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=25').fetchone():
            statement = ''
            for line in V25.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (25, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=26').fetchone():
            statement = ''
            for line in V26.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (26, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=27').fetchone():
            statement = ''
            for line in V27.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (27, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=28').fetchone():
            statement = ''
            for line in V28.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (28, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=29').fetchone():
            statement = ''
            for line in V29.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (29, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=30').fetchone():
            statement = ''
            for line in V30.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (30, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=31').fetchone():
            statement = ''
            for line in V31.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (31, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=32').fetchone():
            statement = ''
            for line in V32.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (32, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=33').fetchone():
            statement = ''
            for line in V33.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (33, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=34').fetchone():
            statement = ''
            for line in V34.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (34, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=35').fetchone():
            statement = ''
            for line in V35.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (35, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=36').fetchone():
            statement = ''
            for line in V36.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (36, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=37').fetchone():
            statement = ''
            for line in V37.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (37, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=38').fetchone():
            statement = ''
            for line in V38.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (38, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=39').fetchone():
            statement = ''
            for line in V39.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (39, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=40').fetchone():
            statement = ''
            for line in V40.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (40, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=41').fetchone():
            statement = ''
            for line in V41.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (41, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=42').fetchone():
            statement = ''
            for line in V42.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (42, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=43').fetchone():
            statement = ''
            for line in V43.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (43, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=44').fetchone():
            statement = ''
            for line in V44.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (44, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=45').fetchone():
            statement = ''
            for line in V45.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (45, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=46').fetchone():
            statement = ''
            for line in V46.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (46, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=47').fetchone():
            statement = ''
            for line in V47.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (47, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=48').fetchone():
            conn.execute('UPDATE companies SET review_invoices=1')
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (48, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=49').fetchone():
            conn.execute('ALTER TABLE companies ADD COLUMN bill_day INTEGER')
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (49, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=50').fetchone():
            conn.execute('ALTER TABLE tenants ADD COLUMN home_property_id INTEGER REFERENCES properties(id)')
            from .tenant_address import link_all_homes
            link_all_homes(conn)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (50, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=51').fetchone():
            statement = ''
            for line in V51.splitlines():
                statement += line + chr(10)
                if sqlite3.complete_statement(statement):
                    conn.execute(statement)
                    statement = ''
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (51, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=52').fetchone():
            for statement in V52.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (52, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=53').fetchone():
            for statement in V53.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (53, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=54').fetchone():
            for statement in V54.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (54, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=55').fetchone():
            for statement in V55.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (55, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=56').fetchone():
            for statement in V56.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (56, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=57').fetchone():
            for statement in V57.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (57, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=58').fetchone():
            for statement in V58.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (58, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=59').fetchone():
            for statement in V59.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (59, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=60').fetchone():
            for statement in V60.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (60, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=61').fetchone():
            for statement in V61.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (61, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=62').fetchone():
            for statement in V62.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (62, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=63').fetchone():
            for statement in V63.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (63, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=64').fetchone():
            for statement in V64.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (64, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=65').fetchone():
            for statement in V65.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (65, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=66').fetchone():
            for statement in V66.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (66, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=67').fetchone():
            for statement in V67.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (67, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=68').fetchone():
            for statement in V68.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (68, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=69').fetchone():
            for statement in V69.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (69, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=70').fetchone():
            conn.execute(V70.strip())
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (70, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=71').fetchone():
            conn.execute(V71.strip())
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (71, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=72').fetchone():
            conn.execute(V72.strip())
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (72, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=73').fetchone():
            conn.execute(V73.strip())
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (73, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=74').fetchone():
            conn.execute(V74.strip())
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (74, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=75').fetchone():
            conn.execute(V75.strip())
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (75, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=76').fetchone():
            for statement in V76.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (76, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=77').fetchone():
            for statement in V77.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (77, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=78').fetchone():
            for statement in V78.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (78, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=79').fetchone():
            for statement in V79.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (79, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=80').fetchone():
            for statement in V80.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (80, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=81').fetchone():
            for statement in V81.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (81, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=82').fetchone():
            for statement in V82.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (82, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=83').fetchone():
            for statement in V83.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (83, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=84').fetchone():
            for statement in V84.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (84, now()))
        if not conn.execute('SELECT 1 FROM schema_migrations WHERE version=85').fetchone():
            for statement in V85.strip().split(';'):
                if statement.strip():
                    conn.execute(statement)
            conn.execute('INSERT INTO schema_migrations VALUES(?,?)', (85, now()))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
