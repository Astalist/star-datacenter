-- 已部署旧版本时执行一次；不改变账号收益数据。
ALTER TABLE account_scan_job ADD COLUMN mode VARCHAR(20) NOT NULL DEFAULT 'reauthorize';
ALTER TABLE account_scan_job ADD COLUMN requested_account_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL DEFAULT '';
