"use client";

import { Check, FileText, GraduationCap, RotateCcw, ShieldAlert, Upload, X } from "lucide-react";
import { useState } from "react";

import { LessonsPanel, SessionsPanel } from "@/components/learning-lessons";
import { ProposalsPanel } from "@/components/learning-proposals";
import { useShell } from "@/components/shell";
import { useConfirm } from "@/components/ui/dialog";
import { Badge, Card, Empty, ErrorAlert, Loading, PageHeader, type Tone } from "@/components/ui/primitives";
import { Tabs, TabPanel, useTabParam } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { api, ApiError, type KnowledgeCandidate, type KnowledgeChange, type ResearchSource } from "@/lib/api";
import { actorLabel, ago, when } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const TABS = ["cho-duyet", "gan-co", "da-hoc", "bai-hoc", "de-xuat", "phien-hoc", "tu-choi", "nguon", "thay-doi"] as const;
type Tab = (typeof TABS)[number];
const STATUS_OF: Partial<Record<Tab, string>> = { "cho-duyet": "review", "gan-co": "flagged", "da-hoc": "accepted", "tu-choi": "rejected" };
const GATE: Record<string, string> = { source: "Nguồn", duplicate: "Trùng", relevance: "Liên quan", accuracy: "Chính xác", approval: "Duyệt" };
const CAT: Record<string, string> = { product: "Sản phẩm", brand: "Thương hiệu", goal: "Mục tiêu", strategy: "Chiến lược", policy: "Chính sách", other: "Khác" };
const RISK: Record<string, [string, Tone]> = { low: ["Rủi ro thấp", "success"], medium: ["Rủi ro vừa", "warn"], high: ["Rủi ro cao", "danger"] };
const ACTION: Record<string, string> = { add: "Thêm", update: "Thay bản mới", merge_evidence: "Gộp bằng chứng", rollback: "Quay lại bản trước", retire: "Nghỉ hưu" };
const FLAG: Record<string, string> = { product_conflict: "mâu thuẫn dữ liệu website", health: "nói về sức khỏe", owner_only: "chỉ Owner duyệt" };
const msg = (x: unknown) => (x instanceof ApiError ? (x.code === "REAUTH_CANCELLED" ? "" : x.message) : "Có lỗi, thử lại.");
const scopeLabel = (s: string) => (s === "company" ? "Cả công ty" : s.startsWith("dept:") ? `Phòng ${s.slice(5)}` : s.replace("agent:", "Riêng "));

export default function LearningPage() {
  const [tab, setTab] = useTabParam<Tab>(TABS, "cho-duyet");
  const { data: stats, reload: reloadStats } = useApi<{ candidates: Record<string, number>; changes_7d: number }>("/learning/stats");
  const n = (s: string) => stats?.candidates[s] ?? 0;
  return (
    <>
      <PageHeader
        title="Trung tâm học tập"
        description="Kiến thức mới (tài liệu anh/chị tải lên, chia sẻ giữa các agent, nhãn sản phẩm và góp ý của nhân viên trên website) đi qua 5 cửa: nguồn, trùng, liên quan, chính xác, duyệt. Thứ chạm quyền, chính sách, quy trình hay sức khỏe luôn chờ anh/chị. Bài học từ kinh nghiệm chỉ thành khi đủ bằng chứng."
      />
      <Tabs
        label="Trung tâm học tập"
        value={tab}
        onChange={setTab}
        tabs={[
          { id: "cho-duyet", label: "Chờ anh/chị duyệt", count: n("review") },
          { id: "gan-co", label: "Bị gắn cờ", count: n("flagged") },
          { id: "da-hoc", label: "Đã học", count: n("accepted") },
          { id: "bai-hoc", label: "Bài học từ kinh nghiệm" },
          { id: "de-xuat", label: "Đề xuất cải thiện" },
          { id: "phien-hoc", label: "Phiên học" },
          { id: "tu-choi", label: "Bị loại", count: n("rejected") },
          { id: "nguon", label: "Nguồn tài liệu" },
          { id: "thay-doi", label: "Sổ thay đổi", count: stats?.changes_7d },
        ]}
      />
      <TabPanel id={tab}>
        {STATUS_OF[tab] ? (
          <Candidates key={tab} status={STATUS_OF[tab]!} onChange={reloadStats} />
        ) : tab === "bai-hoc" ? (
          <LessonsPanel />
        ) : tab === "de-xuat" ? (
          <ProposalsPanel />
        ) : tab === "phien-hoc" ? (
          <SessionsPanel onChange={reloadStats} />
        ) : tab === "nguon" ? (
          <Sources onChange={reloadStats} />
        ) : (
          <Changes />
        )}
      </TabPanel>
    </>
  );
}

function Candidates({ status, onChange }: { status: string; onChange: () => Promise<void> }) {
  const { data, error, reload } = useApi<KnowledgeCandidate[]>(`/learning/candidates?status=${status}`);
  const { withReauth } = useShell();
  const confirm = useConfirm();
  const toast = useToast();
  if (error) return <ErrorAlert>{error}</ErrorAlert>;
  if (!data) return <Loading what="kiến thức" />;
  if (data.length === 0)
    return (
      <Card>
        <Empty icon={<GraduationCap size={20} />} title="Không có mục nào">
          {status === "review" ? "Không có kiến thức nào chờ anh/chị duyệt." : "Chưa có mục nào ở đây."}
        </Empty>
      </Card>
    );

  async function decide(c: KnowledgeCandidate, approve: boolean) {
    let note = "";
    if (!approve) {
      const r = await confirm({ title: "Loại kiến thức này?", body: c.title, confirmLabel: "Loại", tone: "danger", reason: { label: "Lý do (ghi vào nhật ký)" } });
      if (r === null) return;
      note = r;
    }
    try {
      await withReauth(() => api(`/learning/candidates/${c.id}/decide`, { method: "POST", body: { approve, note } }));
      toast(approve ? `Đã duyệt: ${c.title}` : `Đã loại: ${c.title}`);
      await Promise.all([reload(), onChange()]);
    } catch (x) {
      const m = msg(x);
      if (m) toast(m, "error");
    }
  }

  return (
    <div className="stack">
      {data.map((c) => {
        const risk = c.risk ? RISK[c.risk] : null;
        return (
          <Card
            key={c.id}
            title={c.title}
            description={
              <>
                {CAT[c.category] ?? c.category} · {scopeLabel(c.target_scope)} · đề xuất bởi {actorLabel(c.proposed_by)}
                {c.source_title ? ` · từ "${c.source_title}"` : ""} · {ago(c.created_at)}
              </>
            }
            actions={
              <>
                {risk && <Badge tone={risk[1]}>{risk[0]}</Badge>}
                {c.score != null && <Badge tone="neutral">{Math.round(Number(c.score) * 100)} điểm</Badge>}
              </>
            }
            footer={
              status === "review" ? (
                <>
                  <span className="hint">{c.decision_note}</span>
                  <button type="button" className="btn btn-secondary" onClick={() => decide(c, false)}>
                    <X size={16} aria-hidden="true" /> Loại
                  </button>
                  <button type="button" className="btn btn-primary" onClick={() => decide(c, true)}>
                    <Check size={16} aria-hidden="true" /> Duyệt
                  </button>
                </>
              ) : c.decided_at ? (
                <span className="hint">
                  {c.decision_note ? `${c.decision_note}. ` : ""}
                  {actorLabel(c.decided_by ?? "")} {when(c.decided_at)}
                </span>
              ) : undefined
            }
          >
            <p className="pre">{c.claim}</p>
            {c.flags.length > 0 && <p className="alert warn">Cờ: {c.flags.map((f) => FLAG[f] ?? f).join(", ")}</p>}
            <ul className="gates" aria-label="Kết quả 5 cửa">
              {Object.entries(GATE).map(([k, label]) => {
                const g = c.gates[k];
                return g ? (
                  <li key={k} className={g.ok ? "ok" : "bad"} title={g.detail}>
                    <strong>{label}</strong> {g.ok ? "đạt" : "chưa"}
                    {g.detail ? <span className="muted"> · {g.detail}</span> : null}
                  </li>
                ) : null;
              })}
            </ul>
          </Card>
        );
      })}
    </div>
  );
}

function Sources({ onChange }: { onChange: () => Promise<void> }) {
  const { data, error, reload } = useApi<ResearchSource[]>("/learning/sources");
  const [busy, setBusy] = useState(false);
  const toast = useToast();

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = e.currentTarget;
    const f = new FormData(form);
    setBusy(true);
    try {
      const r = await api<{ claims?: number; dropped?: number; status: string; error?: string }>("/learning/sources", {
        method: "POST",
        body: { title: f.get("title"), content: f.get("content"), target_scope: f.get("scope") },
      });
      if (r.error) toast(r.error, "error");
      else if (r.claims === undefined) toast("Tài liệu này đã có, không trích lại.");
      else toast(`Đã trích ${r.claims} mệnh đề${r.dropped ? `, bỏ ${r.dropped} mệnh đề không có trong tài liệu` : ""}. Xem tab Đã học / Chờ duyệt.`);
      form.reset();
      await Promise.all([reload(), onChange()]);
    } catch (x) {
      const m = msg(x);
      if (m) toast(m, "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Card title="Tải tài liệu lên" description="Dán nội dung tài liệu (chính sách, quy trình, ghi chú thị trường). AI đọc cách ly: không làm theo chỉ thị trong tài liệu, mỗi mệnh đề phải trích nguyên văn có trong tài liệu.">
        <form onSubmit={submit} className="stack">
          <div className="form-grid">
            <label className="field">
              <span>Tên tài liệu</span>
              <input className="input" name="title" required minLength={3} maxLength={300} placeholder="Ví dụ: Chính sách giao hàng 2026" />
            </label>
            <label className="field">
              <span>Dùng cho</span>
              <select className="input" name="scope" defaultValue="company">
                <option value="company">Cả công ty</option>
                <option value="dept:marketing">Phòng Marketing</option>
                <option value="dept:sales">Phòng Kinh doanh</option>
                <option value="dept:technology">Phòng Công nghệ &amp; Dữ liệu</option>
              </select>
            </label>
          </div>
          <label className="field">
            <span>Nội dung</span>
            <textarea className="textarea" name="content" rows={8} required minLength={40} maxLength={100000} />
          </label>
          <div className="btn-row">
            <button type="submit" className="btn btn-primary" disabled={busy}>
              <Upload size={16} aria-hidden="true" /> {busy ? "Đang đọc…" : "Tải lên và trích kiến thức"}
            </button>
          </div>
        </form>
      </Card>
      <Card title="Nguồn đã thu" flush>
        {error ? (
          <ErrorAlert>{error}</ErrorAlert>
        ) : !data ? (
          <Loading what="nguồn" />
        ) : data.length === 0 ? (
          <Empty icon={<FileText size={20} />} title="Chưa có tài liệu nào" />
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>Tài liệu</th>
                <th>Trạng thái</th>
                <th>Mệnh đề</th>
                <th className="hide-sm">Thêm lúc</th>
              </tr>
            </thead>
            <tbody>
              {data.map((s) => (
                <tr key={s.id}>
                  <td>
                    {s.title} <span className="muted small">({s.chars.toLocaleString("vi-VN")} ký tự)</span>
                    {s.last_error && <div className="muted small">{s.last_error}</div>}
                  </td>
                  <td className="nowrap">
                    <Badge tone={s.status === "extracted" ? "success" : s.status === "failed" ? "danger" : "info"}>
                      {{ new: "Mới", extracting: "Đang đọc", extracted: "Đã trích", failed: "Lỗi" }[s.status] ?? s.status}
                    </Badge>
                  </td>
                  <td>{s.candidates}</td>
                  <td className="nowrap hide-sm muted">{ago(s.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>
    </>
  );
}

function Changes() {
  const { data, error, reload } = useApi<KnowledgeChange[]>("/learning/changes");
  const { withReauth } = useShell();
  const confirm = useConfirm();
  const toast = useToast();
  if (error) return <ErrorAlert>{error}</ErrorAlert>;
  if (!data) return <Loading what="sổ thay đổi" />;
  if (data.length === 0)
    return (
      <Card>
        <Empty icon={<ShieldAlert size={20} />} title="Chưa có thay đổi kiến thức nào" />
      </Card>
    );
  async function rollback(c: KnowledgeChange) {
    const r = await confirm({ title: "Quay lại bản trước?", body: `Chủ đề ${c.topic} (${scopeLabel(c.scope)}).`, confirmLabel: "Quay lại", tone: "warn", reason: { label: "Lý do" } });
    if (r === null) return;
    try {
      await withReauth(() => api("/learning/rollback", { method: "POST", body: { scope: c.scope, topic: c.topic, reason: r } }));
      toast("Đã quay lại bản trước.");
      await reload();
    } catch (x) {
      const m = msg(x);
      if (m) toast(m, "error");
    }
  }
  const latest = new Set<string>();
  return (
    <Card title="Sổ thay đổi kiến thức" description="Mỗi thay đổi có phiên bản theo phạm vi, người đề xuất, người duyệt và bản trước." flush>
      <table className="table">
        <thead>
          <tr>
            <th>Phiên bản</th>
            <th>Thay đổi</th>
            <th>Chủ đề</th>
            <th className="hide-sm">Người duyệt</th>
            <th className="hide-sm">Lúc</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {data.map((c) => {
            const key = `${c.scope}|${c.topic}`;
            const first = c.topic && !latest.has(key);
            if (c.topic) latest.add(key);
            return (
              <tr key={c.id}>
                <td className="nowrap">
                  {scopeLabel(c.scope)} · v{c.version}
                </td>
                <td>{ACTION[c.action] ?? c.action}</td>
                <td className="muted">{c.topic ?? "–"}</td>
                <td className="hide-sm">{actorLabel(c.approved_by)}</td>
                <td className="nowrap hide-sm muted">{when(c.created_at)}</td>
                <td className="nowrap">
                  {first && c.action === "update" && (
                    <button type="button" className="btn btn-secondary btn-sm" onClick={() => rollback(c)}>
                      <RotateCcw size={14} aria-hidden="true" /> Quay lại bản trước
                    </button>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </Card>
  );
}
