CREATE TABLE IF NOT EXISTS account_upload_group (
 id INT NOT NULL AUTO_INCREMENT PRIMARY KEY, group_key VARCHAR(64) NOT NULL UNIQUE,
 name VARCHAR(100) NOT NULL, description VARCHAR(500) NOT NULL DEFAULT '',
 folder VARCHAR(1024) NOT NULL DEFAULT '', file_pattern VARCHAR(255) NOT NULL DEFAULT '*.mp4,*.mov',
 recursive_enabled BOOLEAN NOT NULL DEFAULT FALSE, system_type VARCHAR(16) NULL,
 deleted BOOLEAN NOT NULL DEFAULT FALSE, created_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3),
 updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT IGNORE INTO account_upload_group(id,group_key,name,description,folder,system_type) VALUES
 (1,'group-default','默认账号组','常规上传账号','D:/StarDataCenter/groups/default','default');
CREATE TABLE IF NOT EXISTS account_group_assignment (
 account_id VARCHAR(64) COLLATE utf8mb4_bin NOT NULL PRIMARY KEY,
 upload_group_id INT NOT NULL DEFAULT 1,
 updated_at DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
INSERT IGNORE INTO account_group_assignment(account_id,upload_group_id)
 SELECT a.account_id,COALESCE(g.id,1) FROM account_info a
 LEFT JOIN account_upload_group g ON g.id=a.account_group AND g.deleted=0 AND (g.system_type IS NULL OR g.system_type<>'offline');
UPDATE account_group_assignment SET upload_group_id=1 WHERE upload_group_id=2;
UPDATE account_info a JOIN account_group_assignment m ON m.account_id=a.account_id
 SET a.account_group=m.upload_group_id;
UPDATE account_upload_group SET deleted=1 WHERE id=2 AND system_type='offline';
