-- ============================================================
-- 迁移脚本：为现有数据库的 knowledgefile 表增加 suffix 字段
-- 用途：记录知识库文件后缀名（统一小写，含点，如 .pdf）
-- 用法：mysql -u<user> -p <database> < knowledge_file_suffix_migration.sql
-- ============================================================

ALTER TABLE `knowledgefile`
  ADD COLUMN `suffix` varchar(32) CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci NULL DEFAULT NULL COMMENT '文件后缀名（小写，含点）'
  AFTER `file_name`;

-- 历史数据回填：从 file_name 最后一个点截取扩展名并转小写
UPDATE `knowledgefile`
  SET `suffix` = LOWER(CONCAT('.', SUBSTRING_INDEX(`file_name`, '.', -1)))
  WHERE `suffix` IS NULL AND `file_name` LIKE '%.%';
