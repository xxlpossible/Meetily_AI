-- ============================================================
-- 迁移脚本：为现有数据库的 meeting 表增加 source 字段
-- 用途：已初始化过数据库的环境，无需重跑 graduation_db.sql
-- 用法：mysql -u<user> -p <database> < meeting_source_migration.sql
-- ============================================================

ALTER TABLE `meeting`
  ADD COLUMN `source` varchar(16) NULL DEFAULT NULL COMMENT '会议来源 realtime实时语音会议 upload上传文件识别'
  AFTER `duration_seconds`;
