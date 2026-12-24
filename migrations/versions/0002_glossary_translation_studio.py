"""Glossary translation studio: projects with glossary and memory, documents, segments and their history."""

from alembic import op

revision = "glossary_translation_studio_01"
down_revision = "0001"

TABLES = tuple(
    f"glossary_translation_studio_{name}"
    for name in ("projects", "terms", "memory", "vectors", "documents", "segments", "history")
)


def upgrade() -> None:
    op.execute("""
    CREATE TABLE glossary_translation_studio_projects (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        name text NOT NULL,
        source_lang text NOT NULL,
        target_lang text NOT NULL,
        upload text,
        import_status text NOT NULL DEFAULT 'none' CHECK (import_status IN ('none', 'working', 'ready', 'failed')),
        import_run int NOT NULL DEFAULT 0,
        import_result jsonb NOT NULL DEFAULT '{}',
        import_error text,
        embedding boolean NOT NULL DEFAULT false,
        figures_status text NOT NULL DEFAULT 'none' CHECK (figures_status IN ('none', 'working', 'ready', 'failed')),
        figures_run int NOT NULL DEFAULT 0,
        figures jsonb,
        figures_error text,
        figures_at timestamptz,
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON glossary_translation_studio_projects (org_id, id DESC);
    CREATE TABLE glossary_translation_studio_terms (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        project_id uuid NOT NULL REFERENCES glossary_translation_studio_projects ON DELETE CASCADE,
        source text NOT NULL,
        target text NOT NULL,
        forbidden text[] NOT NULL,
        note text NOT NULL,
        updated_by text NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE UNIQUE INDEX ON glossary_translation_studio_terms (project_id, lower(source));
    CREATE INDEX ON glossary_translation_studio_terms (org_id, project_id, id DESC);
    CREATE TABLE glossary_translation_studio_memory (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        project_id uuid NOT NULL REFERENCES glossary_translation_studio_projects ON DELETE CASCADE,
        source text NOT NULL,
        target text NOT NULL,
        origin text NOT NULL CHECK (origin IN ('approved', 'tmx', 'sample')),
        created_by text NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now(),
        size int NOT NULL,
        tokens text NOT NULL,
        embedding vector(384)
    );
    CREATE UNIQUE INDEX ON glossary_translation_studio_memory (project_id, md5(source));
    CREATE INDEX ON glossary_translation_studio_memory (org_id, project_id, id DESC);
    CREATE INDEX ON glossary_translation_studio_memory (org_id, project_id, size);
    CREATE INDEX ON glossary_translation_studio_memory (org_id, project_id, id) WHERE embedding IS NULL;
    CREATE TABLE glossary_translation_studio_vectors (
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        hash text NOT NULL,
        embedding vector(384),
        used_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (org_id, hash)
    );
    CREATE INDEX ON glossary_translation_studio_vectors (org_id, used_at DESC);
    CREATE TABLE glossary_translation_studio_documents (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        project_id uuid NOT NULL REFERENCES glossary_translation_studio_projects ON DELETE CASCADE,
        name text NOT NULL,
        tail text NOT NULL,
        task text CHECK (task IN ('fill', 'draft')),
        task_status text NOT NULL DEFAULT 'none' CHECK (task_status IN ('none', 'working', 'ready', 'failed')),
        task_run int NOT NULL DEFAULT 0,
        task_after int NOT NULL DEFAULT 0,
        task_result jsonb NOT NULL DEFAULT '{}',
        task_error text,
        created_by text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON glossary_translation_studio_documents (org_id, project_id, id DESC);
    CREATE TABLE glossary_translation_studio_segments (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        project_id uuid NOT NULL REFERENCES glossary_translation_studio_projects ON DELETE CASCADE,
        document_id uuid NOT NULL REFERENCES glossary_translation_studio_documents ON DELETE CASCADE,
        position int NOT NULL,
        before text NOT NULL,
        source text NOT NULL,
        target text NOT NULL DEFAULT '',
        status text NOT NULL DEFAULT 'new'
            CHECK (status IN ('new', 'draft', 'in_review', 'changes_requested', 'approved')),
        origin text NOT NULL DEFAULT ''
            CHECK (origin IN ('', 'human', 'ai', 'memory-exact', 'memory-adapted', 'memory-fuzzy')),
        score smallint,
        suggestion text NOT NULL DEFAULT '',
        translator text NOT NULL DEFAULT '',
        reviewer text NOT NULL DEFAULT '',
        comment text NOT NULL DEFAULT '',
        version int NOT NULL DEFAULT 1,
        UNIQUE (document_id, position)
    );
    CREATE INDEX ON glossary_translation_studio_segments (org_id, project_id);
    CREATE TABLE glossary_translation_studio_history (
        id uuid PRIMARY KEY DEFAULT uuidv7(),
        org_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
        segment_id uuid NOT NULL REFERENCES glossary_translation_studio_segments ON DELETE CASCADE,
        actor text NOT NULL,
        action text NOT NULL,
        target text NOT NULL,
        comment text NOT NULL,
        created_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE INDEX ON glossary_translation_studio_history (segment_id, id DESC);
    CREATE INDEX ON glossary_translation_studio_history (org_id);
    """)
    for table in TABLES:
        op.execute(f"""
        ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;
        CREATE POLICY own_organization ON {table} TO app
            USING (org_id = nullif(current_setting('app.org_id', true), '')::uuid)
            WITH CHECK (org_id = nullif(current_setting('app.org_id', true), '')::uuid);
        """)


def downgrade() -> None:
    op.execute(f"DROP TABLE {', '.join(reversed(TABLES))}")
