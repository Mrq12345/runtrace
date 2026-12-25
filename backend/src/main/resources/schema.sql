CREATE TABLE IF NOT EXISTS experiment_run (
    id VARCHAR(36) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    material_json CLOB NOT NULL,
    material_version INT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    owner_name VARCHAR(40) DEFAULT 'local' NOT NULL
);
ALTER TABLE experiment_run ADD COLUMN IF NOT EXISTS owner_name VARCHAR(40) DEFAULT 'local' NOT NULL;
CREATE INDEX IF NOT EXISTS experiment_owner_created ON experiment_run (owner_name, created_at, id);
CREATE TABLE IF NOT EXISTS handover_sheet (
    experiment_id VARCHAR(36) PRIMARY KEY REFERENCES experiment_run(id),
    version INT NOT NULL,
    material_version INT NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('NEEDS_INFO', 'READY', 'CONFIRMED')),
    draft_json CLOB NOT NULL,
    confirmed_at TIMESTAMP WITH TIME ZONE,
    confirmed_by VARCHAR(40)
);
ALTER TABLE handover_sheet ADD COLUMN IF NOT EXISTS confirmed_by VARCHAR(40);
UPDATE handover_sheet SET confirmed_by = 'local' WHERE status = 'CONFIRMED' AND confirmed_by IS NULL;

CREATE TABLE IF NOT EXISTS handover_history (
    experiment_id VARCHAR(36) NOT NULL REFERENCES experiment_run(id),
    version INT NOT NULL,
    material_version INT NOT NULL,
    material_json CLOB NOT NULL,
    draft_json CLOB NOT NULL,
    confirmed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    confirmed_by VARCHAR(40) NOT NULL,
    PRIMARY KEY (experiment_id, version)
);
INSERT INTO handover_history (experiment_id, version, material_version, material_json, draft_json, confirmed_at, confirmed_by)
SELECT h.experiment_id, h.version, h.material_version, e.material_json, h.draft_json, h.confirmed_at, h.confirmed_by
FROM handover_sheet h JOIN experiment_run e ON e.id = h.experiment_id
WHERE h.status = 'CONFIRMED' AND h.material_version = e.material_version AND NOT EXISTS (
    SELECT 1 FROM handover_history v WHERE v.experiment_id = h.experiment_id AND v.version = h.version
);

CREATE TABLE IF NOT EXISTS experiment_share (
    experiment_id VARCHAR(36) NOT NULL REFERENCES experiment_run(id),
    member_name VARCHAR(40) NOT NULL,
    PRIMARY KEY (experiment_id, member_name)
);
CREATE INDEX IF NOT EXISTS share_member_index ON experiment_share (member_name);
CREATE TABLE IF NOT EXISTS experiment_attachment (
    id VARCHAR(36) PRIMARY KEY,
    experiment_id VARCHAR(36) NOT NULL REFERENCES experiment_run(id),
    file_name VARCHAR(160) NOT NULL,
    kind VARCHAR(12) NOT NULL CHECK (kind IN ('LOG', 'CONFIG')),
    text_content CLOB NOT NULL,
    size_bytes INT NOT NULL,
    uploaded_at TIMESTAMP WITH TIME ZONE NOT NULL,
    uploaded_by VARCHAR(40) NOT NULL
);
CREATE INDEX IF NOT EXISTS attachment_experiment_index ON experiment_attachment (experiment_id);
CREATE TABLE IF NOT EXISTS diagnosis_run (
    id VARCHAR(36) PRIMARY KEY,
    experiment_id VARCHAR(36) NOT NULL REFERENCES experiment_run(id),
    material_version INT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    created_by VARCHAR(40) NOT NULL
);
CREATE INDEX IF NOT EXISTS diagnosis_experiment_index ON diagnosis_run (experiment_id, created_at, id);
CREATE TABLE IF NOT EXISTS diagnosis_start_request (
    run_id VARCHAR(36) PRIMARY KEY REFERENCES diagnosis_run(id),
    request_json CLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS diagnosis_confirmation (
    run_id VARCHAR(36) PRIMARY KEY REFERENCES diagnosis_run(id),
    result_json CLOB NOT NULL,
    confirmed_at TIMESTAMP WITH TIME ZONE NOT NULL,
    confirmed_by VARCHAR(40) NOT NULL
);
CREATE TABLE IF NOT EXISTS diagnosis_feedback (
    run_id VARCHAR(36) NOT NULL REFERENCES diagnosis_confirmation(run_id),
    actor VARCHAR(40) NOT NULL,
    verdict VARCHAR(24) NOT NULL,
    remarks VARCHAR(400) NOT NULL,
    PRIMARY KEY (run_id, actor)
);
CREATE TABLE IF NOT EXISTS diagnosis_team_memory (
    run_id VARCHAR(36) PRIMARY KEY REFERENCES diagnosis_confirmation(run_id),
    tam_message_id VARCHAR(160) NOT NULL UNIQUE,
    summary VARCHAR(800) NOT NULL
);
