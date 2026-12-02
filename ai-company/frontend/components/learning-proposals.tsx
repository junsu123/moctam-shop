"use client";

import { Lightbulb, X } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useShell } from "@/components/shell";
import { useConfirm } from "@/components/ui/dialog";
import {
  Badge,
  Card,
  Empty,
  ErrorAlert,
  Loading,
  type Tone,
} from "@/components/ui/primitives";
import { useToast } from "@/components/ui/toast";
import {
  api,
  ApiError,
  type Agent,
  type ImprovementProposal,
  type ShadowRun,
} from "@/lib/api";
import { actorLabel, ago } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const STATUS: Record<ImprovementProposal["status"], [string, Tone]> = {
  shadow: ["Đang chạy bóng", "info"],
  ready: ["Chờ anh/chị duyệt", "warn"],
  approved: ["Đã thăng hạng", "success"],
  rejected: ["Bị từ chối", "danger"],
  cancelled: ["Đã hủy", "neutral"],
};
const VERDICT: Record<string, [string, Tone]> = {
  better: ["Bản mới tốt hơn", "success"],
  worse: ["Bản mới kém hơn", "danger"],
  unclear: ["Chưa rõ khác biệt", "neutral"],
  no_data: ["Chưa có dữ liệu", "neutral"],
};
const pt = (v: number | null | undefined) =>
  v == null ? "–" : `${Math.round(v * 100)}`;
const msg = (x: unknown) =>
  x instanceof ApiError
    ? x.code === "REAUTH_CANCELLED"
      ? ""
      : x.message
    : "Có lỗi, thử lại.";

/** Đề xuất cải thiện bộ não: chạy bóng trên việc thật (chỉ chấm, không giao), so sánh theo cặp, anh/chị thăng hạng. */
export function ProposalsPanel() {
  const { data, error, reload } = useApi<ImprovementProposal[]>(
    "/learning/proposals",
  );
  const { data: agents } = useApi<Agent[]>("/agents");
  const { withReauth } = useShell();
  const confirm = useConfirm();
  const toast = useToast();
  const [busy, setBusy] = useState(false);

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    setBusy(true);
    try {
      await withReauth(() =>
        api("/learning/proposals", {
          method: "POST",
          body: {
            agent_key: f.get("agent"),
            note: f.get("note"),
            shadow_target: Number(f.get("target")),
          },
        }),
      );
      toast(
        "Đã tạo bộ não bóng. Sẽ chạy thử trên các việc thật tiếp theo của agent này.",
      );
      form.reset();
      await reload();
    } catch (x) {
      const m = msg(x);
      if (m) toast(m, "error");
    } finally {
      setBusy(false);
    }
  }

  async function cancel(p: ImprovementProposal) {
    const r = await confirm({
      title: "Hủy đề xuất này?",
      body: p.proposal,
      confirmLabel: "Hủy đề xuất",
      tone: "danger",
      reason: { label: "Lý do" },
    });
    if (r === null) return;
    try {
      await withReauth(() =>
        api(`/learning/proposals/${p.id}/cancel`, {
          method: "POST",
          body: { reason: r },
        }),
      );
      toast("Đã hủy đề xuất.");
      await reload();
    } catch (x) {
      const m = msg(x);
      if (m) toast(m, "error");
    }
  }

  return (
    <>
      <p className="alert info">
        <span>
          Mỗi đề xuất là một phiên bản bộ não mới (thêm ghi chú làm việc). Bản
          mới <strong>chạy bóng</strong>: với mỗi việc thật vừa xong, nó viết
          lại kết quả trên đúng đầu vào và bằng chứng của lần chạy thật. Kết quả
          chỉ đem chấm, không giao, không gọi công cụ. Đủ số việc thì so sánh
          theo từng cặp và chờ anh/chị quyết thăng hạng ở trang Phê duyệt. Quay
          lại bản trước luôn là một thao tác.
        </span>
      </p>
      <Card
        title="Đề xuất một ghi chú làm việc"
        description="Ví dụ: 'Câu trả lời FAQ luôn nêu cách dùng cụ thể'. Không đổi được quy tắc cốt lõi hay quyền công cụ."
      >
        <form onSubmit={submit} className="stack">
          <div className="form-grid">
            <label className="field">
              <span>Agent</span>
              <select className="input" name="agent" required defaultValue="">
                <option value="" disabled>
                  Chọn agent
                </option>
                {(agents ?? []).map((a) => (
                  <option key={a.agent_key} value={a.agent_key}>
                    {a.display_name}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>Số việc chạy bóng</span>
              <input
                className="input"
                name="target"
                type="number"
                min={1}
                max={50}
                defaultValue={5}
              />
            </label>
          </div>
          <label className="field">
            <span>Ghi chú làm việc</span>
            <input
              className="input"
              name="note"
              required
              minLength={5}
              maxLength={400}
            />
          </label>
          <div className="btn-row">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <Lightbulb size={16} aria-hidden="true" />{" "}
              {busy ? "Đang tạo…" : "Tạo bộ não bóng"}
            </button>
          </div>
        </form>
      </Card>
      {error ? (
        <ErrorAlert>{error}</ErrorAlert>
      ) : !data ? (
        <Loading what="đề xuất" />
      ) : data.length === 0 ? (
        <Card>
          <Empty icon={<Lightbulb size={20} />} title="Chưa có đề xuất nào">
            Hệ thống tự đề xuất khi có bài học L2 mà agent làm theo được (độ
            dài, tiêu đề dạng câu hỏi, gắn sản phẩm, loại bài).
          </Empty>
        </Card>
      ) : (
        <div className="stack">
          {data.map((p) => (
            <ProposalCard key={p.id} p={p} onCancel={() => cancel(p)} />
          ))}
        </div>
      )}
    </>
  );
}

function ProposalCard({
  p,
  onCancel,
}: {
  p: ImprovementProposal;
  onCancel: () => void;
}) {
  const [open, setOpen] = useState(false);
  const r = p.shadow_results;
  const st = STATUS[p.status];
  const v = r.verdict ? VERDICT[r.verdict] : null;
  return (
    <Card
      title={`${p.agent_name ?? p.agent_key}: bộ não ${p.from_version ?? "?"} → ${p.to_version ?? "?"}`}
      description={`${p.component === "bundle" ? "Bản nháp từ tệp bộ não" : p.proposed_by === "learning_engine" ? "AI đề xuất từ bài học L2" : `Đề xuất của ${actorLabel(p.proposed_by)}`} · ${ago(p.created_at)}`}
      actions={
        <>
          <Badge tone={st[1]}>{st[0]}</Badge>
          {v && r.n ? <Badge tone={v[1]}>{v[0]}</Badge> : null}
        </>
      }
      footer={
        <>
          <span className="hint">
            {p.status_reason ??
              (p.decided_by
                ? `${actorLabel(p.decided_by)} ${ago(p.decided_at ?? p.created_at)}`
                : "")}
          </span>
          {p.runs_done > 0 && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => setOpen(!open)}
            >
              {open ? "Ẩn" : "Xem"} từng việc
            </button>
          )}
          {p.status === "ready" && p.approval_status === "pending" && (
            <Link className="btn btn-primary btn-sm" href="/phe-duyet">
              Duyệt thăng hạng
            </Link>
          )}
          {(p.status === "shadow" || p.status === "ready") && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onCancel}
            >
              <X size={14} aria-hidden="true" /> Hủy
            </button>
          )}
        </>
      }
    >
      <p className="pre">{p.proposal}</p>
      <p>
        Đã chạy bóng <strong>{p.runs_done}</strong>/{p.shadow_target} việc
        {r.n ? (
          <>
            : bản mới thắng {r.wins}, hòa {r.ties}, thua {r.losses}; điểm trung
            bình {pt(r.mean_shadow)} so với {pt(r.mean_real)} của bản đang chạy
            {r.p_sign_flip != null
              ? ` (kiểm định đổi dấu p = ${r.p_sign_flip.toLocaleString("vi-VN")})`
              : ""}
            . {r.advice}
          </>
        ) : (
          "."
        )}
      </p>
      {r.n ? (
        <p className="muted small">
          Thước đo: rubric tất định
          {r.judge_used
            ? " + giám khảo AI khác họ (chưa chắc khớp với anh/chị)"
            : ""}
          . Trượt cổng bắt buộc: bản mới {r.gate_failed_shadow}, bản đang chạy{" "}
          {r.gate_failed_real}. Chi phí chạy bóng{" "}
          {Number(r.cost_usd ?? 0).toFixed(4)} USD.
        </p>
      ) : null}
      {open && <Runs id={p.id} />}
    </Card>
  );
}

function Runs({ id }: { id: string }) {
  const { data, error } = useApi<ShadowRun[]>(`/learning/proposals/${id}/runs`);
  if (error) return <ErrorAlert>{error}</ErrorAlert>;
  if (!data) return <Loading what="lần chạy bóng" />;
  return (
    <table className="table">
      <thead>
        <tr>
          <th>Việc</th>
          <th>Bản đang chạy</th>
          <th>Bản mới</th>
        </tr>
      </thead>
      <tbody>
        {data.map((r) => (
          <tr key={r.id}>
            <td>
              <Link href={`/viec/${r.task_id}`}>{r.title}</Link>
              {r.error && <div className="muted small">Lỗi: {r.error}</div>}
            </td>
            <td>
              {r.real_score
                ? `${pt(r.real_score.auto)}${r.real_score.gate_failed ? " (trượt cổng)" : ""}`
                : "–"}
            </td>
            <td>
              {r.shadow_score
                ? `${pt(r.shadow_score.auto)}${r.shadow_score.gate_failed ? " (trượt cổng)" : ""}`
                : r.status === "pending"
                  ? "đang chờ"
                  : "–"}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
