ALTER TABLE account_upload_audit_day
  ADD INDEX idx_audit_period(account_id,stat_date,pass_rate,uploaded_count,normal_count);
