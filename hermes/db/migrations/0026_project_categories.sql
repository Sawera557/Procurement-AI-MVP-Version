-- 0026_project_categories.sql
-- User-defined project categories (Business, Content, Engineering,
-- Courses & Education, …) created from the UI. They replace the fixed
-- business/engineering `kind` flag as the way projects are grouped.

CREATE TABLE IF NOT EXISTS project_categories (
    category_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    slug        text NOT NULL UNIQUE,
    name        text NOT NULL,
    emoji       text,
    position    int  NOT NULL DEFAULT 0,
    created_at  timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE projects ADD COLUMN IF NOT EXISTS category_id uuid
    REFERENCES project_categories (category_id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS projects_category_idx ON projects (category_id);

-- Seed the categories the UI ships with (no-ops if they already exist).
INSERT INTO project_categories (slug, name, emoji, position) VALUES
    ('business',          'Business',            U&'\+01F4CA', 1),
    ('content',           'Content',             U&'\+01F4DD', 2),
    ('engineering',       'Engineering',         U&'\2699',    3),
    ('courses-education', 'Courses & Education', U&'\+01F393', 4)
ON CONFLICT (slug) DO NOTHING;

-- Existing projects keep working: map their old `kind` onto a category.
UPDATE projects p
SET category_id = c.category_id
FROM project_categories c
WHERE p.category_id IS NULL
  AND c.slug = CASE WHEN p.kind = 'business' THEN 'business' ELSE 'engineering' END;
