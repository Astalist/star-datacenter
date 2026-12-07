-- 扫码取得的公开账号资料；保留 account_info 原有业务字段。
CREATE TABLE IF NOT EXISTS account_profile (
  account_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
  nickname VARCHAR(255) NULL,
  avatar_url VARCHAR(2048) NULL,
  signature VARCHAR(2000) NULL,
  region VARCHAR(255) NULL,
  following_count BIGINT UNSIGNED NULL,
  total_favorited BIGINT UNSIGNED NULL,
  collected_at DATETIME(3) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
