"""Evaluation Service bản đầu (BRAIN_SPEC §8) + giải quyết bất đồng (AGENT_DESIGN §6).

- `experience_records`: mỗi việc đã kết thúc (trừ việc review) có một bản ghi kinh nghiệm; điểm do Evaluation Service ghi,
  KHÔNG do agent làm việc tự chấm. Phản hồi người đến muộn (Owner gỡ bài, góp ý) thì bản ghi được chấm lại (`status = pending`).
- `evaluation_results`: kết quả từng tầng chấm (tất định / người / kinh doanh / LLM-judge khác họ), mỗi tầng một dòng mỗi bản ghi.
- `collaboration_sessions`: một lần "hỏi ý kiến" nhiều agent cho cùng câu hỏi; ghi các phương án, bằng chứng, điểm và ai quyết.

Revision ID: 0007_evaluation
Revises: 0006_publishing
"""

from alembic import op

revision = "0007_evaluation"
down_revision = "0006_publishing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE experience_records (
          id uuid PRIMARY KEY,
          agent_key text NOT NULL,
          task_id uuid NOT NULL UNIQUE REFERENCES tasks(id) ON DELETE CASCADE,
          brain_id uuid,
          task_type text NOT NULL,
          outcome text NOT NULL CHECK (outcome IN ('completed','cancelled','failed')),
          inputs_digest text NOT NULL,
          output_digest text,
          human_verdict text,
          business_metrics jsonb NOT NULL DEFAULT '{}',
          observed_window text,
          score numeric(4,3),
          score_breakdown jsonb NOT NULL DEFAULT '{}',
          rubric_version text,
          status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','scored')),
          created_at timestamptz NOT NULL DEFAULT now(),
          scored_at timestamptz
        );
        CREATE INDEX experience_records_agent ON experience_records(agent_key, created_at DESC);
        CREATE INDEX experience_records_pending ON experience_records(status) WHERE status = 'pending';

        CREATE TABLE evaluation_results (
          id uuid PRIMARY KEY,
          experience_id uuid NOT NULL REFERENCES experience_records(id) ON DELETE CASCADE,
          evaluator text NOT NULL CHECK (evaluator IN ('deterministic','human','business','llm_judge')),
          rubric_key text NOT NULL,
          rubric_version text NOT NULL,
          score numeric(4,3),
          weight numeric(4,3) NOT NULL DEFAULT 0,
          details jsonb NOT NULL DEFAULT '{}',
          evaluator_model_id text,
          created_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (experience_id, evaluator)
        );

        CREATE TABLE collaboration_sessions (
          id uuid PRIMARY KEY,
          root_task_id uuid REFERENCES tasks(id) ON DELETE CASCADE,
          task_id uuid NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
          topic_key text NOT NULL,
          topic text NOT NULL,
          options jsonb NOT NULL DEFAULT '[]',
          evidence jsonb NOT NULL DEFAULT '{}',
          status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','decided','escalated')),
          decision jsonb,
          decided_by text,
          created_at timestamptz NOT NULL DEFAULT now(),
          decided_at timestamptz,
          UNIQUE (task_id, topic_key)
        );
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS collaboration_sessions, evaluation_results, experience_records")
