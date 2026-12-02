"""Đề xuất cải thiện bộ não + chạy bóng (BRAIN_SPEC §9 "Thăng hạng an toàn", Sprint 5c).

- `improvement_proposals`: một đề xuất đổi bộ não của một agent (AI đề xuất từ bài học L2, Owner gõ, hoặc bản nháp từ tệp
  YAML được đưa vào chạy bóng). Trỏ tới phiên bản bộ não `shadow` cần thử, bản gốc, số việc cần chạy bóng, kết quả so sánh,
  phê duyệt thăng hạng. Mỗi agent chỉ một đề xuất đang chạy bóng / chờ duyệt.
- `brain_shadow_runs`: mỗi việc thật đã xong của agent được chạy lại BƯỚC VIẾT KẾT QUẢ với bộ não mới trên đúng đầu vào và
  bằng chứng của lần chạy thật. Kết quả chỉ đem chấm (tất định + giám khảo khác họ), không giao, không gọi công cụ.

Revision ID: 0010_brain_shadow
Revises: 0009_learning_5b
"""

from alembic import op

revision = "0010_brain_shadow"
down_revision = "0009_learning_5b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE improvement_proposals (
          id uuid PRIMARY KEY,
          agent_key text NOT NULL REFERENCES agents(agent_key),
          component text NOT NULL CHECK (component IN ('working_notes','bundle')),
          proposal text NOT NULL,
          change jsonb NOT NULL DEFAULT '{}',
          evidence jsonb NOT NULL DEFAULT '[]',
          base_brain_id uuid REFERENCES agent_brains(id),
          brain_id uuid NOT NULL REFERENCES agent_brains(id),
          shadow_target int NOT NULL DEFAULT 5 CHECK (shadow_target BETWEEN 1 AND 50),
          shadow_results jsonb NOT NULL DEFAULT '{}',
          approval_id uuid REFERENCES approvals(id),
          status text NOT NULL DEFAULT 'shadow' CHECK (status IN ('shadow','ready','approved','rejected','cancelled')),
          status_reason text,
          proposed_by text NOT NULL,
          decided_by text,
          decided_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE UNIQUE INDEX improvement_proposals_one_open ON improvement_proposals(agent_key) WHERE status IN ('shadow','ready');
        CREATE UNIQUE INDEX improvement_proposals_brain ON improvement_proposals(brain_id);
        CREATE INDEX improvement_proposals_recent ON improvement_proposals(created_at DESC);

        CREATE TABLE brain_shadow_runs (
          id uuid PRIMARY KEY,
          proposal_id uuid NOT NULL REFERENCES improvement_proposals(id) ON DELETE CASCADE,
          brain_id uuid NOT NULL REFERENCES agent_brains(id),
          task_id uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
          status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','done','failed')),
          real_score jsonb,
          shadow_score jsonb,
          shadow_output jsonb,
          cost_usd numeric(12,6) NOT NULL DEFAULT 0,
          error text,
          attempts int NOT NULL DEFAULT 0,
          created_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz,
          UNIQUE (brain_id, task_id)
        );
        CREATE INDEX brain_shadow_runs_pending ON brain_shadow_runs(created_at) WHERE status = 'pending';
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS brain_shadow_runs, improvement_proposals")
