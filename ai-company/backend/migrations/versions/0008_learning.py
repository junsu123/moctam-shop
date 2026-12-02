"""Learning Engine phần 5a (BRAIN_SPEC §7.1–7.2): đường duyệt kiến thức mới qua 5 cửa, có phiên bản và rollback.

- `research_sources`: nguồn đã thu (tài liệu Owner tải lên, trang web, dữ liệu website, kết quả task). Lưu nội dung (giới hạn) + hash.
- `knowledge_candidates` (có từ 4a): thêm nguồn, chủ đề, loại, điểm từng cửa, rủi ro, cờ, quyết định, mục trí nhớ đã ghi.
- `knowledge_approvals`: mỗi quyết định trên một ứng viên (tự động bởi Validator hoặc Owner), kèm lý do.
- `knowledge_changes`: sổ thay đổi kiến thức (Knowledge Version Manager): thêm / thay bản / gộp bằng chứng / rollback, số
  phiên bản tăng theo phạm vi, diff, nguồn, người đề xuất, người duyệt, kết quả kiểm tra, bản trước.
- `semantic_memories`: Learning Engine được cập nhật bằng chứng (gộp bằng chứng khi trùng, LT-03), qua RLS.

Revision ID: 0008_learning
Revises: 0007_evaluation
"""

from alembic import op

revision = "0008_learning"
down_revision = "0007_evaluation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE research_sources (
          id uuid PRIMARY KEY,
          kind text NOT NULL CHECK (kind IN ('upload','url','website','task','message')),
          title text NOT NULL,
          url text,
          content text NOT NULL DEFAULT '',
          content_hash text NOT NULL,
          trust text NOT NULL CHECK (trust IN ('owner','internal','verified_external','unverified_external')),
          robots_ok boolean,
          tos_note text,
          added_by text NOT NULL,
          status text NOT NULL DEFAULT 'new' CHECK (status IN ('new','extracting','extracted','failed')),
          extracted_at timestamptz,
          last_error text,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (content_hash)
        );

        ALTER TABLE knowledge_candidates
          ADD COLUMN source_id uuid REFERENCES research_sources(id) ON DELETE SET NULL,
          ADD COLUMN kind text NOT NULL DEFAULT 'semantic' CHECK (kind IN ('semantic','procedural')),
          ADD COLUMN category text NOT NULL DEFAULT 'other' CHECK (category IN ('product','brand','goal','strategy','policy','other')),
          ADD COLUMN topic text,
          ADD COLUMN gates jsonb NOT NULL DEFAULT '{}',
          ADD COLUMN score numeric(4,3),
          ADD COLUMN risk text CHECK (risk IN ('low','medium','high')),
          ADD COLUMN flags text[] NOT NULL DEFAULT '{}',
          ADD COLUMN dup_of_memory_id uuid,
          ADD COLUMN resulting_memory_id uuid,
          ADD COLUMN approval_id uuid,
          ADD COLUMN decided_by text,
          ADD COLUMN decided_at timestamptz,
          ADD COLUMN decision_note text,
          ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now();
        ALTER TABLE knowledge_candidates DROP CONSTRAINT knowledge_candidates_status_check;
        ALTER TABLE knowledge_candidates ADD CONSTRAINT knowledge_candidates_status_check
          CHECK (status IN ('pending','review','accepted','rejected','duplicate','flagged'));
        CREATE INDEX knowledge_candidates_status ON knowledge_candidates(status, created_at);

        CREATE TABLE knowledge_approvals (
          id uuid PRIMARY KEY,
          candidate_id uuid NOT NULL REFERENCES knowledge_candidates(id) ON DELETE CASCADE,
          decision text NOT NULL CHECK (decision IN ('accepted','rejected','duplicate','flagged','review')),
          decided_by text NOT NULL,
          reason text,
          resulting_memory_id uuid,
          created_at timestamptz NOT NULL DEFAULT now()
        );

        CREATE TABLE knowledge_changes (
          id uuid PRIMARY KEY,
          scope text NOT NULL,
          topic text,
          version int NOT NULL,
          action text NOT NULL CHECK (action IN ('add','update','merge_evidence','rollback','retire')),
          memory_id uuid,
          previous_memory_id uuid,
          candidate_id uuid,
          diff jsonb NOT NULL DEFAULT '{}',
          sources jsonb NOT NULL DEFAULT '[]',
          proposed_by text,
          approved_by text NOT NULL,
          checks jsonb NOT NULL DEFAULT '{}',
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (scope, version)
        );
        CREATE INDEX knowledge_changes_topic ON knowledge_changes(scope, topic, version DESC);

        GRANT UPDATE ON semantic_memories TO aico_learning;
        CREATE POLICY sub_update_s ON semantic_memories FOR UPDATE TO aico_learning
          USING (EXISTS (SELECT 1 FROM agent_memories m WHERE m.id = memory_id))
          WITH CHECK (EXISTS (SELECT 1 FROM agent_memories m WHERE m.id = memory_id));
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS sub_update_s ON semantic_memories;
        REVOKE UPDATE ON semantic_memories FROM aico_learning;
        DROP TABLE IF EXISTS knowledge_changes, knowledge_approvals;
        DELETE FROM knowledge_candidates WHERE status IN ('review','flagged');
        ALTER TABLE knowledge_candidates DROP CONSTRAINT knowledge_candidates_status_check;
        ALTER TABLE knowledge_candidates ADD CONSTRAINT knowledge_candidates_status_check
          CHECK (status IN ('pending','accepted','rejected','duplicate'));
        DROP INDEX IF EXISTS knowledge_candidates_status;
        ALTER TABLE knowledge_candidates
          DROP COLUMN source_id, DROP COLUMN kind, DROP COLUMN category, DROP COLUMN topic, DROP COLUMN gates, DROP COLUMN score,
          DROP COLUMN risk, DROP COLUMN flags, DROP COLUMN dup_of_memory_id, DROP COLUMN resulting_memory_id, DROP COLUMN approval_id,
          DROP COLUMN decided_by, DROP COLUMN decided_at, DROP COLUMN decision_note, DROP COLUMN updated_at;
        DROP TABLE IF EXISTS research_sources;
        """
    )
