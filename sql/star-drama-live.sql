CREATE TABLE IF NOT EXISTS star_drama_live_run (
  run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin PRIMARY KEY,
  started_at DATETIME(3) NOT NULL,
  finished_at DATETIME(3) NULL,
  published_from DATE NOT NULL,
  published_through DATE NOT NULL,
  status VARCHAR(20) NOT NULL,
  mode VARCHAR(20) NOT NULL DEFAULT 'legacy',
  eligible_accounts INT NOT NULL,
  requested_accounts INT NOT NULL,
  completed_accounts INT NOT NULL DEFAULT 0,
  failed_accounts INT NOT NULL DEFAULT 0,
  item_count INT NOT NULL DEFAULT 0,
  request_count INT NOT NULL DEFAULT 0,
  KEY idx_drama_live_run_started (started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS star_drama_live_account_run (
  run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  account_id VARCHAR(64) NOT NULL,
  status VARCHAR(20) NOT NULL,
  task_count INT NOT NULL,
  item_count INT NOT NULL,
  request_count INT NOT NULL,
  queried_tasks INT NOT NULL DEFAULT 0,
  elapsed_ms BIGINT NOT NULL DEFAULT 0,
  error_code VARCHAR(100) NULL,
  finished_at DATETIME(3) NOT NULL,
  PRIMARY KEY (run_id, account_id),
  KEY idx_drama_live_account (account_id, finished_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS star_drama_live_item (
  account_id VARCHAR(64) NOT NULL,
  item_id VARCHAR(64) NOT NULL,
  task_id VARCHAR(64) NOT NULL,
  drama_name VARCHAR(255) NULL,
  task_name VARCHAR(500) NOT NULL,
  title TEXT NULL,
  published_at DATETIME NOT NULL,
  cumulative_revenue DECIMAL(20,3) NULL,
  cumulative_views BIGINT NULL,
  run_id CHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  collected_at DATETIME(3) NOT NULL,
  PRIMARY KEY (account_id, item_id),
  KEY idx_drama_live_published (published_at),
  KEY idx_drama_live_name_date (drama_name, published_at),
  KEY idx_drama_live_task (task_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
