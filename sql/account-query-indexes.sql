-- 在已有库运行一次；新建库结构也包含此索引。
ALTER TABLE account_day_details
  ADD INDEX idx_account_period_cover(is_baseline,stat_date,account_id,revenue,views),
  ALGORITHM=INPLACE, LOCK=NONE;

ALTER TABLE material_day_details
  ADD INDEX idx_material_rollup(material_id,stat_date,is_baseline,revenue,views,cumulative_revenue,cumulative_views),
  ALGORITHM=INPLACE, LOCK=NONE;

-- Cover date-range material aggregation so a 30-day scan does not perform a clustered-row lookup per daily record.
ALTER TABLE material_day_details
  ADD INDEX idx_material_period_cover(is_baseline,stat_date,material_id,revenue,views,cumulative_revenue,cumulative_views),
  ALGORITHM=INPLACE, LOCK=NONE;
