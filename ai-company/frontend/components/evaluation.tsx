"use client";

import { Gauge, Scale, UserCheck } from "lucide-react";
import Link from "next/link";

import { Badge, Card, Empty, ErrorAlert, Loading } from "@/components/ui/primitives";
import type { AgentEvaluation, TaskEvaluation } from "@/lib/api";
import { ago, when } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const LAYER: Record<string, string> = {
  deterministic: "Kiểm tra tất định",
  human: "Phản hồi của anh/chị",
  business: "Kết quả kinh doanh",
  llm_judge: "Giám khảo AI khác họ",
};
const VERDICT: Record<string, [string, "success" | "warn" | "danger" | "neutral"]> = {
  approved: ["Duyệt nguyên văn", "success"],
  approved_after_changes: ["Sửa rồi duyệt", "warn"],
  changes_requested: ["Yêu cầu sửa", "warn"],
  feedback: ["Có góp ý", "warn"],
  rejected: ["Từ chối", "danger"],
  retracted: ["Bị gỡ", "danger"],
  web_approved: ["Nhân viên duyệt nguyên văn", "success"],
  web_edited: ["Nhân viên sửa rồi đăng", "warn"],
  web_rejected: ["Nhân viên từ chối", "danger"],
  web_retracted: ["Nhân viên gỡ bài", "danger"],
};
const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v * 100)}`);
const ci = (c: [number, number] | null) => (c ? `${pct(c[0])}–${pct(c[1])}` : null);

/** Tab "Đánh giá" của một agent: KPI do Evaluation Service chấm độc lập, luôn kèm số mẫu và khoảng tin cậy. */
export function AgentEvaluationTab({ agentKey }: { agentKey: string }) {
  const { data: k, error } = useApi<AgentEvaluation>(`/agents/${agentKey}/evaluation`);
  if (error) return <ErrorAlert>{error}</ErrorAlert>;
  if (!k) return <Loading what="đánh giá" />;
  const j = k.judge_agreement;
  return (
    <>
      {!k.enough && (
        <p className="alert info">
          Mới có {k.samples} việc được chấm trong {k.days} ngày. Cần ít nhất 5 việc để bắt đầu so sánh; dưới 30 việc thì khoảng tin cậy còn rộng.
        </p>
      )}
      <div className="grid-stats">
        <Card flush>
          <div className="stat">
            <span className="stat-label">
              <span className="stat-icon">
                <Gauge size={16} aria-hidden="true" />
              </span>
              Điểm trung bình
            </span>
            <span className="stat-value">
              {pct(k.mean)} <small>/ 100</small>
            </span>
            <span className="stat-foot">
              {k.samples} việc{ci(k.ci95) ? `, khoảng tin cậy 95%: ${ci(k.ci95)}` : ""}
            </span>
          </div>
        </Card>
        <Card flush>
          <div className="stat">
            <span className="stat-label">
              <span className="stat-icon info">
                <UserCheck size={16} aria-hidden="true" />
              </span>
              Anh/chị duyệt nguyên văn
            </span>
            <span className="stat-value">{k.human.rate == null ? "–" : `${pct(k.human.rate)}%`}</span>
            <span className="stat-foot">
              {k.human.verbatim}/{k.human.samples} việc có phản hồi{ci(k.human.ci95) ? `, khoảng tin cậy ${ci(k.human.ci95)}%` : ""}
            </span>
          </div>
        </Card>
        <Card flush>
          <div className="stat">
            <span className="stat-label">
              <span className="stat-icon warn">
                <Scale size={16} aria-hidden="true" />
              </span>
              Giám khảo AI khớp với anh/chị
            </span>
            <span className="stat-value">{j.kappa == null ? "–" : j.kappa.toFixed(2)}</span>
            <span className="stat-foot">
              {j.samples} mẫu so sánh; {j.weight > 0 ? `đang tính ${pct(j.weight)}% vào điểm` : "chưa tính vào điểm (cần ≥ 50 mẫu, kappa ≥ 0,6)"}
            </span>
          </div>
        </Card>
      </div>
      <Card
        title="Độ tin cậy theo loại việc"
        description="Từ phản hồi của người trong 90 ngày (anh/chị và nhân viên duyệt bản nháp trên website): duyệt nguyên văn = 1 đạt, sửa rồi duyệt = 0,6 đạt, từ chối hoặc gỡ = không đạt."
        flush
      >
        {k.reliability.length === 0 ? (
          <Empty icon={<UserCheck size={20} />} title="Chưa có phản hồi của người" />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Loại việc</th>
                <th>Độ tin cậy</th>
                <th>Khoảng 90%</th>
                <th className="hide-sm">Phản hồi</th>
              </tr>
            </thead>
            <tbody>
              {k.reliability.map((r) => (
                <tr key={r.task_type}>
                  <td>{r.task_type}</td>
                  <td>{pct(r.mean)}%</td>
                  <td className="muted">
                    {pct(r.lo)}–{pct(r.hi)}%
                  </td>
                  <td className="hide-sm muted">
                    {r.n} lần ({r.success.toLocaleString("vi-VN")} đạt / {r.failure.toLocaleString("vi-VN")} không đạt)
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
      <Card title="Việc đã chấm gần đây" description="Người làm không tự chấm: điểm do Evaluation Service chấm, phản hồi của anh/chị nặng nhất." flush>
        {k.recent.length === 0 ? (
          <Empty icon={<Gauge size={20} />} title="Chưa có việc nào được chấm">
            Việc kết thúc sẽ được chấm trong khoảng một phút.
          </Empty>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Việc</th>
                <th>Điểm</th>
                <th>Phản hồi của anh/chị</th>
                <th className="hide-sm">Chấm lúc</th>
              </tr>
            </thead>
            <tbody>
              {k.recent.map((r) => {
                const v = r.human_verdict ? VERDICT[r.human_verdict] : null;
                return (
                  <tr key={r.id}>
                    <td>
                      <Link href={`/viec/${r.task_id}`}>{r.title}</Link>
                      {r.gate_failed && <span className="muted"> (trượt kiểm tra bắt buộc)</span>}
                    </td>
                    <td className="nowrap">{pct(r.score == null ? null : Number(r.score))}</td>
                    <td className="nowrap">{v ? <Badge tone={v[1]}>{v[0]}</Badge> : <span className="muted">Chưa có</span>}</td>
                    <td className="nowrap hide-sm muted">{r.scored_at ? <time dateTime={r.scored_at} title={when(r.scored_at)}>{ago(r.scored_at)}</time> : "–"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

/** Ô "Đánh giá độc lập" trong trang một việc. */
export function TaskEvaluationCard({ e }: { e: TaskEvaluation | null }) {
  if (!e) return null;
  if (e.status === "pending") {
    return (
      <Card title="Đánh giá độc lập">
        <p className="muted">Đang chờ Evaluation Service chấm (khoảng một phút).</p>
      </Card>
    );
  }
  const det = e.results.find((r) => r.evaluator === "deterministic");
  const items = (det?.details.items ?? []) as { key: string; ok: boolean; desc: string; gate: boolean; detail: unknown }[];
  const v = e.human_verdict ? VERDICT[e.human_verdict] : null;
  return (
    <Card
      title="Đánh giá độc lập"
      description="Agent không tự chấm việc của mình. Trượt kiểm tra bắt buộc thì điểm bằng 0."
      actions={
        <>
          {v && <Badge tone={v[1]}>{v[0]}</Badge>}
          <Badge tone={e.breakdown.gate_failed ? "danger" : "neutral"}>{pct(e.score)} / 100</Badge>
        </>
      }
    >
      <table className="table">
        <thead>
          <tr>
            <th>Tầng</th>
            <th>Điểm</th>
            <th>Trọng số</th>
          </tr>
        </thead>
        <tbody>
          {e.results.map((r) => (
            <tr key={r.evaluator}>
              <td>
                {LAYER[r.evaluator] ?? r.evaluator}
                {r.evaluator === "llm_judge" && Number(r.weight) === 0 && <span className="muted"> (chỉ tham khảo, chưa đủ độ khớp)</span>}
              </td>
              <td>{pct(r.score == null ? null : Number(r.score))}</td>
              <td>{pct(Number(r.weight))}%</td>
            </tr>
          ))}
        </tbody>
      </table>
      {items.length > 0 && (
        <ul className="plain-list checklist">
          {items.map((i) => (
            <li key={i.key} className={i.ok ? "ok" : "bad"}>
              {i.ok ? "Đạt" : "Chưa đạt"}: {i.desc}
              {i.gate && <span className="muted"> (bắt buộc)</span>}
              {!i.ok && i.detail && (Array.isArray(i.detail) ? i.detail.length > 0 : String(i.detail)) ? (
                <span className="muted"> {Array.isArray(i.detail) ? i.detail.join("; ") : String(i.detail)}</span>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
