-- One finalizable account/day row. Counts are video rows from successful uploads.
CREATE TABLE IF NOT EXISTS account_upload_audit_day (
  stat_date DATE NOT NULL,
  account_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  uploaded_count INT UNSIGNED NOT NULL DEFAULT 0,
  normal_count INT UNSIGNED NOT NULL DEFAULT 0,
  reviewing_count INT UNSIGNED NOT NULL DEFAULT 0,
  rejected_count INT UNSIGNED NOT NULL DEFAULT 0,
  reduced_count INT UNSIGNED NOT NULL DEFAULT 0,
  private_count INT UNSIGNED NOT NULL DEFAULT 0,
  deleted_count INT UNSIGNED NOT NULL DEFAULT 0,
  pending_count INT UNSIGNED NOT NULL DEFAULT 0,
  pass_rate DECIMAL(7,6) NULL COMMENT 'normal_count/uploaded_count, 0..1',
  checked_at DATETIME(6) NOT NULL,
  finalized_at DATETIME(6) NULL COMMENT 'Third/late check timestamp',
  is_final TINYINT(1) NOT NULL DEFAULT 0,
  check_round TINYINT UNSIGNED NOT NULL DEFAULT 0,
  error_code VARCHAR(100) NULL,
  PRIMARY KEY(stat_date,account_id),
  KEY idx_audit_date(stat_date,pass_rate),
  KEY idx_audit_account(account_id,stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS account_upload_audit_video (
  stat_date DATE NOT NULL,
  account_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  item_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  task_id VARCHAR(64) NULL,
  title TEXT NULL,
  uploaded_at DATETIME NULL,
  status_code VARCHAR(32) NOT NULL DEFAULT 'pending',
  status_text VARCHAR(255) NULL,
  raw_status JSON NULL,
  checked_at DATETIME(6) NOT NULL,
  PRIMARY KEY(stat_date,account_id,item_id),
  KEY idx_audit_video_date(stat_date,status_code),
  KEY idx_audit_video_account(account_id,stat_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS account_upload_audit_run (
  run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  started_at DATETIME(6) NOT NULL,
  finished_at DATETIME(6) NULL,
  stat_date DATE NOT NULL,
  check_round TINYINT UNSIGNED NOT NULL,
  scheduled_slot CHAR(5) NULL,
  is_final TINYINT(1) NOT NULL DEFAULT 0,
  status VARCHAR(20) NOT NULL DEFAULT 'running',
  account_count INT UNSIGNED NOT NULL DEFAULT 0,
  checked_count INT UNSIGNED NOT NULL DEFAULT 0,
  error_count INT UNSIGNED NOT NULL DEFAULT 0,
  error_message VARCHAR(500) NULL,
  KEY idx_audit_run_date(stat_date,started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
