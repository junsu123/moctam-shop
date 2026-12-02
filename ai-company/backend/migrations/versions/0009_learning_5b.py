"""Learning Engine phần 5b (BRAIN_SPEC §7.3–7.4, §7.1 Learning Scheduler + Memory Manager).

- `website_feedback`: kết quả nhân viên duyệt bản nháp AI trên website (`/api/sync/feedback`), nối về task. Vào điểm đánh
  giá (phản hồi người), ghi chú hướng dẫn cho agent, và mẫu sửa lặp lại → ứng viên quy tắc phong cách.
- `experience_lessons`: thống kê thang bằng chứng cho từng (agent, loại việc, đặc trưng = giá trị): cỡ mẫu, chênh lệch,
  khoảng tin cậy bootstrap, P(tốt hơn) Beta, p hoán vị, số phép so sánh, gây nhiễu, mức L0–L2, mục trí nhớ đã ghi, hạn xem lại.
- `learning_sessions`: phiên học (theo lịch / sau thất bại / Owner bấm), mục tiêu, ngân sách, kết quả.

Revision ID: 0009_learning_5b
Revises: 0008_learning
"""

from alembic import op

revision = "0009_learning_5b"
down_revision = "0008_learning"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE website_feedback (
          client_ref text PRIMARY KEY,
          kind text NOT NULL,
          task_id uuid REFERENCES tasks(id) ON DELETE SET NULL,
          agent_key text,
          status text NOT NULL CHECK (status IN ('pending','approved','edited','rejected','retracted','other')),
          note text,
          reviewed_at timestamptz,
          first_seen_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          applied_status text,           -- trạng thái đã áp dụng (chấm lại + ghi chú hướng dẫn): khác `status` thì cần áp dụng lại
          applied_at timestamptz
        );
        CREATE INDEX website_feedback_task ON website_feedback(task_id);
        CREATE INDEX website_feedback_reviewed ON website_feedback(reviewed_at DESC);

        CREATE TABLE experience_lessons (
          id uuid PRIMARY KEY,
          agent_key text NOT NULL,
          task_type text NOT NULL,
          feature text NOT NULL,
          value text NOT NULL,
          label text NOT NULL,
          level text NOT NULL CHECK (level IN ('L0','L1','L2','L3')),
          n_a int NOT NULL,
          n_b int NOT NULL,
          mean_a numeric(5,3) NOT NULL,
          mean_b numeric(5,3) NOT NULL,
          diff numeric(5,3) NOT NULL,
          ci_low numeric(5,3),
          ci_high numeric(5,3),
          p_better numeric(5,3),
          p_perm numeric(6,4) NOT NULL,
          k_tests int NOT NULL,
          confounders jsonb NOT NULL DEFAULT '[]',
          sample_ids jsonb NOT NULL DEFAULT '[]',
          method_version text NOT NULL,
          memory_id uuid,
          review_at timestamptz,
          first_seen_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (agent_key, task_type, feature, value)
        );
        CREATE INDEX experience_lessons_level ON experience_lessons(level, updated_at DESC);

        CREATE TABLE learning_sessions (
          id uuid PRIMARY KEY,
          agent_key text REFERENCES agents(agent_key),   -- NULL = phiên học toàn công ty (theo lịch)
          goal text NOT NULL,
          trigger text NOT NULL CHECK (trigger IN ('schedule','failure','owner')),
          budget_usd numeric(10,4) NOT NULL DEFAULT 0 CHECK (budget_usd >= 0),
          spent_usd numeric(12,6) NOT NULL DEFAULT 0,
          status text NOT NULL DEFAULT 'running' CHECK (status IN ('running','completed','failed')),
          summary jsonb NOT NULL DEFAULT '{}',
          error text,
          created_by text NOT NULL,
          started_at timestamptz NOT NULL DEFAULT now(),
          finished_at timestamptz
        );
        CREATE UNIQUE INDEX learning_sessions_one_running ON learning_sessions(coalesce(agent_key, '*')) WHERE status = 'running';
        CREATE INDEX learning_sessions_recent ON learning_sessions(started_at DESC);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS learning_sessions, experience_lessons, website_feedback")
