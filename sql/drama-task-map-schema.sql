-- Independent task-to-drama mapping. Existing business tables are unchanged.
CREATE TABLE IF NOT EXISTS star_drama_task_map (
  task_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  drama_name VARCHAR(255) NULL COMMENT 'NULL means the drama has not been verified',
  source VARCHAR(32) NOT NULL DEFAULT 'unknown' COMMENT 'manual, star_task, star_aweme_task, upload_cache, ori_tasks or unknown',
  updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (task_id),
  KEY idx_drama_name (drama_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS star_drama_task_account_day (
  stat_date DATE NOT NULL,
  task_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  account_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
  revenue DECIMAL(20,3) NULL,
  views BIGINT NULL,
  PRIMARY KEY (stat_date,task_id,account_id),
  KEY idx_drama_task_day (task_id,stat_date,account_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
