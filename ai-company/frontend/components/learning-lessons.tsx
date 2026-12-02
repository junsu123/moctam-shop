"use client";

import { FlaskConical, Play, Sparkles } from "lucide-react";
import { useState } from "react";

import { useShell } from "@/components/shell";
import {
  Badge,
  Card,
  Empty,
  ErrorAlert,
  Loading,
} from "@/components/ui/primitives";
import { useToast } from "@/components/ui/toast";
import {
  api,
  ApiError,
  type ExperienceLesson,
  type LearningSession,
} from "@/lib/api";
import { actorLabel, ago, when } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const n2 = (v: number | string | null) =>
  v == null ? "–" : Number(v).toFixed(2).replace(".", ",");
const TRIGGER: Record<string, string> = {
  schedule: "Theo lịch",
  failure: "Sau việc bị từ chối",
  owner: "Anh/chị bấm",
};
const WHY: Record<string, string> = {
  failed: "thất bại",
  rejected: "anh/chị từ chối",
  retracted: "anh/chị gỡ bài",
  web_rejected: "nhân viên website từ chối",
  web_retracted: "nhân viên website gỡ bài",
};

/** Bài học rút từ kinh nghiệm theo thang bằng chứng: L2 = tương quan đủ mẫu, L1 = gợi ý chưa kiểm chứng. */
export function LessonsPanel() {
  const { data, error } = useApi<ExperienceLesson[]>("/learning/lessons");
  if (error) return <ErrorAlert>{error}</ErrorAlert>;
  if (!data) return <Loading what="bài học" />;
  return (
    <>
      <p className="alert info">
        <span>
          Bài học được tính từ điểm đánh giá độc lập của các việc đã làm (không
          phải agent tự nhận). <strong>L2 – tương quan</strong>: từ 10 mẫu, khác
          biệt vượt mức nhiễu sau khi đã trừ hao cho việc thử nhiều đặc điểm
          cùng lúc. <strong>L1 – gợi ý</strong>: ít mẫu hơn, chỉ để agent tham
          khảo. Tương quan chưa phải nhân quả; muốn chắc chắn cần thử nghiệm
          A/B.
        </span>
      </p>
      {data.length === 0 ? (
        <Card>
          <Empty icon={<FlaskConical size={20} />} title="Chưa có bài học nào">
            Mỗi loại việc cần ít nhất 6 việc đã chấm điểm; bài học L2 cần từ 10
            việc và khác biệt rõ.
          </Empty>
        </Card>
      ) : (
        <div className="stack">
          {data.map((l) => {
            const up = Number(l.diff) > 0;
            return (
              <Card
                key={l.id}
                title={`${l.agent_name ?? l.agent_key} · «${l.task_type}»: ${l.label}`}
                description={`Cập nhật ${ago(l.updated_at)}${l.review_at ? ` · xem lại trước ${when(l.review_at)}` : ""}`}
                actions={
                  <>
                    <Badge tone={l.level === "L2" ? "success" : "info"}>
                      {l.level === "L2" ? "L2 · tương quan" : "L1 · gợi ý"}
                    </Badge>
                    <Badge tone={up ? "success" : "warn"}>
                      {up ? "điểm cao hơn" : "điểm thấp hơn"}
                    </Badge>
                  </>
                }
              >
                <p>
                  Điểm trung bình <strong>{n2(l.mean_a)}</strong> so với{" "}
                  {n2(l.mean_b)} ở các việc còn lại ({l.n_a}/{l.n_b} mẫu).
                  {l.ci_low != null && l.level === "L2"
                    ? ` Khoảng tin cậy của chênh lệch: ${n2(l.ci_low)} đến ${n2(l.ci_high)}.`
                    : ""}
                </p>
                <p className="muted small">
                  Kiểm định hoán vị p ={" "}
                  {Number(l.p_perm).toLocaleString("vi-VN")} (đã thử {l.k_tests}{" "}
                  đặc điểm)
                  {l.p_better != null
                    ? ` · P(tốt hơn) theo Beta = ${n2(l.p_better)}`
                    : ""}{" "}
                  · phương pháp {l.method_version}
                </p>
                {l.confounders.length > 0 && (
                  <p className="alert warn small">
                    Có thể gây nhiễu: {l.confounders.join("; ")}.
                  </p>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}

/** Phiên học: theo lịch (21:30), sau việc bị từ chối, hoặc anh/chị bấm Học ngay. */
export function SessionsPanel({ onChange }: { onChange: () => Promise<void> }) {
  const { data, error, reload } =
    useApi<LearningSession[]>("/learning/sessions");
  const { withReauth } = useShell();
  const toast = useToast();
  const [busy, setBusy] = useState(false);

  async function runNow() {
    setBusy(true);
    try {
      const r = await withReauth(() =>
        api<LearningSession>("/learning/sessions", {
          method: "POST",
          body: {},
        }),
      );
      const t = r.summary.totals;
      toast(
        t
          ? `Xong phiên học: ${t.L2} bài học, ${t.L1} gợi ý, gom ${t.consolidated} trải nghiệm cũ.`
          : "Xong phiên học.",
      );
      await Promise.all([reload(), onChange()]);
    } catch (x) {
      const m =
        x instanceof ApiError
          ? x.code === "REAUTH_CANCELLED"
            ? ""
            : x.message
          : "Có lỗi, thử lại.";
      if (m) toast(m, "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Card
        title="Phiên học"
        description="Mỗi tối sau 21:30 hệ thống tự học: nhập phản hồi của nhân viên trên website, gom các góp ý lặp lại thành quy tắc chờ anh/chị duyệt, rút bài học từ kinh nghiệm, gom trí nhớ cũ hơn 90 ngày. Agent có từ 2 việc bị từ chối sẽ được học thêm ngay."
        actions={
          <button
            type="button"
            className="btn btn-primary"
            onClick={runNow}
            disabled={busy}
          >
            <Play size={16} aria-hidden="true" />{" "}
            {busy ? "Đang học…" : "Học ngay"}
          </button>
        }
      />
      {error ? (
        <ErrorAlert>{error}</ErrorAlert>
      ) : !data ? (
        <Loading what="phiên học" />
      ) : data.length === 0 ? (
        <Card>
          <Empty icon={<Sparkles size={20} />} title="Chưa có phiên học nào" />
        </Card>
      ) : (
        <div className="stack">
          {data.map((s) => {
            const t = s.summary.totals;
            const gaps = Object.entries(s.summary.agents ?? {}).flatMap(
              ([a, p]) => (p.gaps ?? []).map((g) => ({ ...g, agent: a })),
            );
            return (
              <Card
                key={s.id}
                title={s.goal}
                description={`${TRIGGER[s.trigger]} · ${s.agent_name ?? "Cả công ty"} · ${actorLabel(s.created_by)} · ${when(s.started_at)}`}
                actions={
                  <Badge
                    tone={
                      s.status === "completed"
                        ? "success"
                        : s.status === "failed"
                          ? "danger"
                          : "info"
                    }
                  >
                    {
                      {
                        running: "Đang chạy",
                        completed: "Xong",
                        failed: "Lỗi",
                      }[s.status]
                    }
                  </Badge>
                }
              >
                {t && (
                  <p>
                    {t.L2} bài học (L2), {t.L1} gợi ý (L1), {t.written} lần ghi
                    trí nhớ, {t.retired} bài học hết bằng chứng; gom{" "}
                    {t.consolidated} trải nghiệm cũ.
                    {s.summary.feedback?.not_configured
                      ? " Chưa kết nối website nên chưa nhập phản hồi của nhân viên."
                      : s.summary.feedback?.seen != null
                        ? ` Phản hồi website: ${s.summary.feedback.seen} bản nháp, áp dụng ${s.summary.feedback.applied ?? 0}.`
                        : ""}
                    {s.summary.style?.proposed
                      ? ` ${s.summary.style.proposed} quy tắc phong cách mới chờ anh/chị duyệt.`
                      : ""}
                  </p>
                )}
                {s.error && <p className="alert danger">Lỗi: {s.error}</p>}
                {gaps.length > 0 && (
                  <details>
                    <summary>
                      Lỗ hổng cần học ({gaps.length} việc bị từ chối / thất bại)
                    </summary>
                    <ul>
                      {gaps.map((g) => (
                        <li key={`${g.agent}-${g.task_id}`}>
                          {g.agent}: {g.title} ({WHY[g.why] ?? g.why})
                          {g.note ? ` · góp ý: ${g.note}` : ""}
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
              </Card>
            );
          })}
        </div>
      )}
    </>
  );
}
