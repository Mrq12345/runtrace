CREATE TABLE IF NOT EXISTS experiment_run (
    id VARCHAR(36) PRIMARY KEY,
    name VARCHAR(120) NOT NULL,
    material_json LONGTEXT NOT NULL,
    material_version INT NOT NULL,
    created_at TIMESTAMP(6) NOT NULL,
    owner_name VARCHAR(40) NOT NULL DEFAULT 'local',
    KEY experiment_owner_created (owner_name, created_at DESC, id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS handover_sheet (
    experiment_id VARCHAR(36) PRIMARY KEY,
    version INT NOT NULL,
    material_version INT NOT NULL,
    status VARCHAR(16) NOT NULL CHECK (status IN ('NEEDS_INFO', 'READY', 'CONFIRMED')),
    draft_json LONGTEXT NOT NULL,
    confirmed_at TIMESTAMP(6) NULL,
    confirmed_by VARCHAR(40),
    FOREIGN KEY (experiment_id) REFERENCES experiment_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS handover_history (
    experiment_id VARCHAR(36) NOT NULL,
    version INT NOT NULL,
    material_version INT NOT NULL,
    material_json LONGTEXT NOT NULL,
    draft_json LONGTEXT NOT NULL,
    confirmed_at TIMESTAMP(6) NOT NULL,
    confirmed_by VARCHAR(40) NOT NULL,
    PRIMARY KEY (experiment_id, version),
    FOREIGN KEY (experiment_id) REFERENCES experiment_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS experiment_share (
    experiment_id VARCHAR(36) NOT NULL,
    member_name VARCHAR(40) NOT NULL,
    PRIMARY KEY (experiment_id, member_name),
    KEY share_member_index (member_name, experiment_id),
    FOREIGN KEY (experiment_id) REFERENCES experiment_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS experiment_attachment (
    id VARCHAR(36) PRIMARY KEY,
    experiment_id VARCHAR(36) NOT NULL,
    file_name VARCHAR(160) NOT NULL,
    kind VARCHAR(12) NOT NULL CHECK (kind IN ('LOG', 'CONFIG')),
    text_content LONGTEXT NOT NULL,
    size_bytes INT NOT NULL,
    uploaded_at TIMESTAMP(6) NOT NULL,
    uploaded_by VARCHAR(40) NOT NULL,
    KEY attachment_experiment_index (experiment_id, uploaded_at DESC, id),
    FOREIGN KEY (experiment_id) REFERENCES experiment_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS diagnosis_run (
    id VARCHAR(36) PRIMARY KEY,
    experiment_id VARCHAR(36) NOT NULL,
    material_version INT NOT NULL,
    created_at TIMESTAMP(6) NOT NULL,
    created_by VARCHAR(40) NOT NULL,
    KEY diagnosis_experiment_index (experiment_id, created_at DESC, id DESC),
    FOREIGN KEY (experiment_id) REFERENCES experiment_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS diagnosis_start_request (
    run_id VARCHAR(36) PRIMARY KEY,
    request_json LONGTEXT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES diagnosis_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS diagnosis_confirmation (
    run_id VARCHAR(36) PRIMARY KEY,
    result_json LONGTEXT NOT NULL,
    confirmed_at TIMESTAMP(6) NOT NULL,
    confirmed_by VARCHAR(40) NOT NULL,
    FOREIGN KEY (run_id) REFERENCES diagnosis_run(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS diagnosis_feedback (
    run_id VARCHAR(36) NOT NULL,
    actor VARCHAR(40) NOT NULL,
    verdict VARCHAR(24) NOT NULL,
    remarks VARCHAR(400) NOT NULL,
    PRIMARY KEY (run_id, actor),
    FOREIGN KEY (run_id) REFERENCES diagnosis_confirmation(run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
CREATE TABLE IF NOT EXISTS diagnosis_team_memory (
    run_id VARCHAR(36) PRIMARY KEY,
    tam_message_id VARCHAR(160) NOT NULL UNIQUE,
    summary VARCHAR(800) NOT NULL,
    FOREIGN KEY (run_id) REFERENCES diagnosis_confirmation(run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
