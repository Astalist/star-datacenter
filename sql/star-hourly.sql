CREATE TABLE IF NOT EXISTS star_hourly_run (
 run_id CHAR(32) CHARACTER SET ascii PRIMARY KEY,
 started_at DATETIME(6) NOT NULL,
 finished_at DATETIME(6) NULL,
 published_from DATE NOT NULL,
 published_through DATE NOT NULL,
 status VARCHAR(20) NOT NULL,
 requested_accounts INT NOT NULL,
 completed_accounts INT NOT NULL DEFAULT 0,
 failed_accounts INT NOT NULL DEFAULT 0,
 item_count INT NOT NULL DEFAULT 0,
 request_count INT NOT NULL DEFAULT 0,
 KEY idx_hourly_started(started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS star_hourly_account_run (
 run_id CHAR(32) CHARACTER SET ascii NOT NULL,
 account_id VARCHAR(64) NOT NULL,
 status VARCHAR(20) NOT NULL,
 task_count INT NOT NULL DEFAULT 0,
 queried_tasks INT NOT NULL DEFAULT 0,
 item_count INT NOT NULL DEFAULT 0,
 daily_count INT NOT NULL DEFAULT 0,
 request_count INT NOT NULL DEFAULT 0,
 error_code VARCHAR(150) NULL,
 finished_at DATETIME(6) NULL,
 PRIMARY KEY(run_id,account_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS star_hourly_item_day (
 material_id VARCHAR(64) NOT NULL,
 stat_date DATE NOT NULL,
 account_id VARCHAR(64) NOT NULL,
 task_id VARCHAR(64) NULL,
 task_name VARCHAR(500) NULL,
 title TEXT NOT NULL,
 published_at DATETIME NOT NULL,
 cumulative_revenue DECIMAL(20,3) NULL,
 cumulative_views BIGINT NULL,
 revenue DECIMAL(20,3) NULL,
 views BIGINT NULL,
 daily_written TINYINT NOT NULL,
 run_id CHAR(32) CHARACTER SET ascii NOT NULL,
 collected_at DATETIME(6) NOT NULL,
 PRIMARY KEY(material_id,stat_date),
 KEY idx_hourly_account_day(stat_date,account_id),
 KEY idx_hourly_run(run_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
