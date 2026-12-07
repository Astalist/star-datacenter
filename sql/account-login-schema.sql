-- 登录服务运行记录；不更改 account_info 的业务字段，也不在中台存 Cookie。
CREATE TABLE IF NOT EXISTS account_login_binding (
  account_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
  scan_account_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL UNIQUE,
  expected_user_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL UNIQUE,
  enabled BOOLEAN NOT NULL DEFAULT TRUE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_scan_job (
  id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
  account_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
  scan_account_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
  expected_user_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL,
  service_url VARCHAR(500) NOT NULL,
  login_profile_root VARCHAR(1024) NOT NULL,
  mode VARCHAR(20) NOT NULL DEFAULT 'reauthorize',
  requested_account_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL DEFAULT '',
  state VARCHAR(32) NOT NULL,
  message VARCHAR(500) NOT NULL DEFAULT '',
  error_code VARCHAR(64) NOT NULL DEFAULT '',
  requested_at DATETIME(3) NOT NULL,
  finished_at DATETIME(3) NULL,
  INDEX idx_scan_account(account_id,requested_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS app_settings (
  namespace VARCHAR(64) NOT NULL PRIMARY KEY,
  value_json JSON NOT NULL,
  updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS account_status_event (
  id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  event_id VARCHAR(128) COLLATE utf8mb4_bin NOT NULL UNIQUE,
  account_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL,
  status VARCHAR(32) NOT NULL,
  source VARCHAR(32) NOT NULL,
  error_code VARCHAR(64) NOT NULL DEFAULT '',
  message VARCHAR(500) NOT NULL DEFAULT '',
  observed_at DATETIME(3) NOT NULL,
  received_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
  applied BOOLEAN NOT NULL DEFAULT FALSE,
  INDEX idx_status_account(account_id,applied,observed_at,id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
