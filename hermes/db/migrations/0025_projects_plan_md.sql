-- Add plan_md column to projects table for storing project plans
-- This column is used by the Projects API but was missing from the original schema

ALTER TABLE IF EXISTS projects
ADD COLUMN IF NOT EXISTS plan_md text;

COMMENT ON COLUMN projects.plan_md IS 'Markdown plan for the project (used by Plan then Build workflow)';