-- ============================================================
-- 迁移脚本：为现有数据库的 meeting 表增加 duration_seconds 字段
-- 用途：已初始化过数据库的环境，无需重跑 graduation_db.sql
-- 用法：mysql -u<user> -p <database> < meeting_duration_migration.sql
-- ============================================================

ALTER TABLE `meeting`
  ADD COLUMN `duration_seconds` int NULL DEFAULT NULL COMMENT '会议时长（秒）'
  AFTER `need_summary`;
