-- MySQL 8; no foreign keys and no material_info.
-- account_info keeps the user's eight business fields.
CREATE TABLE IF NOT EXISTS account_info (
 account_id VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL COMMENT '账号唯一标识',
 total_revenue DECIMAL(20,3) NULL COMMENT '最新有效累计收益，元；未知为NULL',
 total_views BIGINT NULL COMMENT '最新有效累计播放量，未知为NULL',
 total_tasks INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '已接取任务去重数量',
 total_follows BIGINT NULL COMMENT '最新粉丝数，未知为NULL',
 account_status VARCHAR(32) NOT NULL DEFAULT 'unknown' COMMENT '账号状态，源库未提供时unknown',
 account_group INT NOT NULL DEFAULT 0 COMMENT '所属分组，0为尚未分组',
 platform VARCHAR(32) NULL COMMENT '平台',
 PRIMARY KEY(account_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS account_day_details (
 account_id VARCHAR(64) NOT NULL COMMENT '唯一所属账号',
 `date` DATETIME(6) NOT NULL COMMENT '同批次刷新开始时间；历史导入仅有日期，使用当日00:00',
 task_id VARCHAR(64) NOT NULL COMMENT '唯一所属任务',
 material_id VARCHAR(64) NOT NULL COMMENT '发布作品ID',
 revenue DECIMAL(20,3) NULL COMMENT '当天截至刷新时的新增，可负；基线行NULL',
 views BIGINT NULL COMMENT '当天截至刷新时的播放增量，可负；基线行NULL',
 cumulative_revenue DECIMAL(20,3) NULL COMMENT '截至该日最新有效累计收益，元',
 cumulative_views BIGINT NULL COMMENT '截至该日最新有效累计播放',
 is_baseline TINYINT(1) NOT NULL DEFAULT 0 COMMENT '1为期初余额，不计入日收益',
 stat_date DATE NOT NULL COMMENT '刷新锚点归属日，用于同日唯一约束',
 CHECK (stat_date=DATE(`date`)),
 PRIMARY KEY(account_id,task_id,material_id,stat_date),
 UNIQUE KEY uk_account_material_day(material_id,stat_date),
 KEY idx_account_date(account_id,stat_date,task_id),
 KEY idx_account_day(stat_date,account_id),
 KEY idx_account_period_cover(is_baseline,stat_date,account_id,revenue,views)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;

CREATE TABLE IF NOT EXISTS material_day_details (
 material_id VARCHAR(64) NOT NULL COMMENT '发布作品ID',
 task_id VARCHAR(64) NOT NULL COMMENT '唯一所属任务',
 account_id VARCHAR(64) NOT NULL COMMENT '唯一所属账号',
 `date` DATETIME(6) NOT NULL COMMENT '同批次刷新开始时间；历史导入仅有日期，使用当日00:00',
 revenue DECIMAL(20,3) NULL COMMENT '当天截至刷新时的新增，可负；基线行NULL',
 views BIGINT NULL COMMENT '当天截至刷新时的播放增量，可负；基线行NULL',
 cumulative_revenue DECIMAL(20,3) NULL COMMENT '截至该日最新有效累计收益，元',
 cumulative_views BIGINT NULL COMMENT '截至该日最新有效累计播放',
 is_baseline TINYINT(1) NOT NULL DEFAULT 0 COMMENT '1为期初余额，不计入日收益',
 stat_date DATE NOT NULL COMMENT '刷新锚点归属日',
 CHECK (stat_date=DATE(`date`)),
 PRIMARY KEY(material_id,stat_date),
 KEY idx_material_task(task_id,stat_date,material_id),
 KEY idx_material_date(stat_date,material_id),
 KEY idx_material_account(account_id,stat_date),
 KEY idx_material_period_cover(is_baseline,stat_date,material_id,revenue,views,cumulative_revenue,cumulative_views),
 KEY idx_material_rollup(material_id,stat_date,is_baseline,revenue,views,cumulative_revenue,cumulative_views)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin;
