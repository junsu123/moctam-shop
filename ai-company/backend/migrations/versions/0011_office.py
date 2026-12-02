"""Văn phòng 3D: họp giao ban hằng ngày + sổ đồng bộ dữ liệu website (DECISIONS lần 6, Sprint 5d).

- `standups`: mỗi ngày (giờ Việt Nam) tối đa một buổi giao ban. Biên bản tổng hợp **tất định** từ bảng `tasks`
  (hôm qua xong gì, đang làm gì, vướng gì), không gọi model nên không tốn ngân sách. Lỡ giờ quá hạn chạy bù thì ghi
  `skipped` kèm lý do, để Owner biết hôm đó không họp.
- `sync_runs`: mỗi lần đồng bộ với website (nhãn sản phẩm, kết quả duyệt bản nháp): ai yêu cầu, lúc nào, kết quả, mã lỗi.
  Mỗi loại tối đa một lượt đang chờ/đang chạy (chỉ mục duy nhất một phần), nên bấm "Đồng bộ ngay" nhiều lần không chạy trùng.

Revision ID: 0011_office
Revises: 0010_brain_shadow
"""

from alembic import op

revision = "0011_office"
down_revision = "0010_brain_shadow"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE standups (
          id uuid PRIMARY KEY,
          day date NOT NULL UNIQUE,
          scheduled_at timestamptz NOT NULL,
          started_at timestamptz NOT NULL,
          ends_at timestamptz NOT NULL,
          status text NOT NULL CHECK (status IN ('held','skipped')),
          trigger text NOT NULL CHECK (trigger IN ('schedule','owner')),
          attendees text[] NOT NULL DEFAULT '{}',
          report jsonb NOT NULL DEFAULT '{}',
          method_version int NOT NULL,
          created_by text NOT NULL,
          created_at timestamptz NOT NULL DEFAULT now(),
          CHECK (ends_at >= started_at)
        );
        CREATE INDEX standups_recent ON standups(started_at DESC);

        CREATE TABLE sync_runs (
          id uuid PRIMARY KEY,
          kind text NOT NULL CHECK (kind IN ('products','feedback')),
          trigger text NOT NULL CHECK (trigger IN ('schedule','owner')),
          status text NOT NULL CHECK (status IN ('queued','running','ok','not_configured','failed')),
          requested_by text NOT NULL,
          summary jsonb NOT NULL DEFAULT '{}',
          error_code text,
          created_at timestamptz NOT NULL DEFAULT now(),
          started_at timestamptz,
          finished_at timestamptz
        );
        CREATE UNIQUE INDEX sync_runs_one_open ON sync_runs(kind) WHERE status IN ('queued','running');
        CREATE INDEX sync_runs_recent ON sync_runs(kind, created_at DESC);
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS sync_runs, standups")
