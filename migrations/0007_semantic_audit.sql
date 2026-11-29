-- 0007_semantic_audit.sql
-- Add semantic_audit and confidence_summary columns to extractions table

ALTER TABLE extractions ADD COLUMN semantic_audit TEXT DEFAULT '{}';
ALTER TABLE extractions ADD COLUMN confidence_summary TEXT DEFAULT '{}';
