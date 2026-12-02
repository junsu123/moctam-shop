"use client";

import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Badge, Card, ErrorAlert, Loading, type Tone } from "@/components/ui/primitives";
import { useToast } from "@/components/ui/toast";
import { api, ApiError, type SyncJob, type SyncRun, type SyncStatus } from "@/lib/api";
import { ago, when } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const STATUS: Record<SyncRun["status"], [string, Tone]> = {
  queued: ["Đang chờ chạy", "info"],
  running: ["Đang đồng bộ", "info"],
  ok: ["Thành công", "success"],
  not_configured: ["Chưa kết nối website", "warn"],
  failed: ["Lỗi", "danger"],
};
const SUMMARY: Record<string, string> = {
  added: "mới",
  updated: "cập nhật",
  unchanged: "không đổi",
  retired: "ngừng bán",
  seen: "đã xem",
  new: "mới",
  changed: "đổi",
  applied: "đã áp dụng",
  unmatched: "không khớp",
};

function summary(r: SyncRun): string {
  const parts = Object.entries(r.summary ?? {})
    .filter(([, v]) => v > 0)
    .map(([k, v]) => `${v} ${SUMMARY[k] ?? k}`);
  return parts.length ? parts.join(", ") : "không có thay đổi";
}

/** Đồng bộ dữ liệu website: tự chạy mỗi giờ; Owner xem lần gần nhất và bấm "Đồng bộ ngay" ngay trong trang quản trị. */
export function SyncStatusCard() {
  const toast = useToast();
  const { data, error, reload } = useApi<SyncStatus>("/sync");
  const [busy, setBusy] = useState("");
  const open = data?.jobs.some((j) => j.open);

  useEffect(() => {
    if (!open) return;
    const t = setInterval(reload, 2500); // có lượt đang chờ/chạy: hỏi lại tới khi xong
    return () => clearInterval(t);
  }, [open, reload]);

  async function runNow(j: SyncJob) {
    setBusy(j.kind);
    try {
      const r = await api<SyncRun & { already: boolean }>(`/sync/${j.kind}/run`, { method: "POST" });
      toast(r.already ? "Đang có một lượt đồng bộ, chờ lượt đó xong." : "Đã xếp lượt đồng bộ, worker chạy trong vài giây.");
      await reload();
    } catch (x) {
      toast(x instanceof ApiError ? x.message : "Có lỗi, thử lại.", "error");
    } finally {
      setBusy("");
    }
  }

  return (
    <Card
      title="Đồng bộ dữ liệu website"
      description="Tự chạy mỗi giờ, chỉ đọc qua API có khóa phạm vi. Không đổi giá, kho hay đơn."
      actions={
        <Link href="/cai-dat?tab=website" className="btn btn-ghost btn-sm">
          Kết nối
        </Link>
      }
      flush
    >
      {error && <ErrorAlert>{error}</ErrorAlert>}
      {!data ? (
        !error && <Loading what="trạng thái đồng bộ" />
      ) : (
        <ul className="kv sync-list">
          {data.jobs.map((j) => {
            const cur = j.open ?? j.last;
            const st = cur ? STATUS[cur.status] : null;
            return (
              <li key={j.kind} data-sync={j.kind}>
                <div className="sync-main">
                  <b>{j.label}</b>
                  <span className="muted xs">
                    {j.last_ok?.finished_at ? `Lần cuối thành công ${ago(j.last_ok.finished_at)}: ${summary(j.last_ok)}` : "Chưa đồng bộ thành công lần nào"}
                    {j.next_at && ` · lần tới ${when(j.next_at)}`}
                    {cur?.status === "failed" && cur.error_code && ` · mã lỗi ${cur.error_code}`}
                  </span>
                </div>
                <div className="row">
                  {st && <Badge tone={st[1]}>{st[0]}</Badge>}
                  <button type="button" className="btn btn-secondary btn-sm" disabled={!!j.open || busy === j.kind} onClick={() => runNow(j)} aria-label={`Đồng bộ ngay: ${j.label}`}>
                    <RefreshCw size={14} aria-hidden="true" className={j.open ? "spin" : ""} /> Đồng bộ ngay
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
