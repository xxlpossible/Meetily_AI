-- ============================================================
-- 迁移脚本：为现有数据库的 meeting 表增加 meeting_number 字段
-- 用途：记录实时会议的 9 位数字会议号（入会凭证），并建立唯一索引
-- 用法：mysql -u<user> -p <database> < meeting_number_migration.sql
-- ============================================================

ALTER TABLE `meeting`
  ADD COLUMN `meeting_number` varchar(9) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL DEFAULT NULL COMMENT '9位数字会议号（入会凭证）'
  AFTER `meeting_name`,
  ADD UNIQUE INDEX `uk_meeting_meeting_number`(`meeting_number` ASC) USING BTREE;
