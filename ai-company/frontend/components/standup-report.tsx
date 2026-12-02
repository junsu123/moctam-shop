"use client";

import Link from "next/link";

import { Badge } from "@/components/ui/primitives";
import type { Standup, StandupItem } from "@/lib/api";
import { clock, dayLabel, usd, when } from "@/lib/format";
import { DEPT } from "@/lib/labels";

function Items({ items, more }: { items: StandupItem[]; more: number }) {
  if (!items.length) return <span className="subtle">—</span>;
  return (
    <ul className="su-items">
      {items.map((i) => (
        <li key={i.id}>
          <Link href={`/viec/${i.id}`}>{i.title}</Link>
        </li>
      ))}
      {more > items.length && <li className="subtle">và {more - items.length} việc khác</li>}
    </ul>
  );
}

/** Biên bản một buổi giao ban: mỗi agent đã xong gì, đang làm gì, vướng gì (số liệu thật từ bảng việc). */
export function StandupReport({ s }: { s: Standup }) {
  if (s.status === "skipped") {
    return (
      <p className="muted">
        {dayLabel(s.day)}: không họp. {s.report.reason}
      </p>
    );
  }
  const t = s.report.totals;
  const people = s.report.people ?? [];
  return (
    <div className="stack">
      <p className="muted small">
        {dayLabel(s.started_at)} · bắt đầu {clock(s.started_at).slice(0, 5)}
        {s.trigger === "owner" ? " (anh/chị bấm Họp ngay)" : ""} · tổng hợp việc từ {when(s.report.since)} · {t?.present ?? 0} agent dự
        {t && t.absent > 0 ? `, ${t.absent} vắng` : ""}
      </p>
      {t && (
        <div className="row">
          <Badge tone="success">{t.done} việc xong</Badge>
          <Badge tone="info">{t.doing} việc đang làm</Badge>
          <Badge tone={t.blocked ? "warn" : "neutral"}>{t.blocked} việc vướng</Badge>
          <Badge>Chi phí AI {usd(t.spent_usd, 3)}</Badge>
        </div>
      )}
      <div className="table-wrap">
        <table className="table su-table">
          <thead>
            <tr>
              <th scope="col">Agent</th>
              <th scope="col">Đã xong</th>
              <th scope="col">Đang làm</th>
              <th scope="col">Đang vướng</th>
              <th scope="col" className="num">
                Chi phí
              </th>
            </tr>
          </thead>
          <tbody>
            {people.map((p) => (
              <tr key={p.agent_key} className={p.present ? "" : "su-absent"}>
                <th scope="row">
                  <Link href={`/agent/${p.agent_key}`}>{p.display_name}</Link>
                  <span className="subtle xs">{p.present ? DEPT[p.department] ?? p.department : "Vắng (tạm dừng)"}</span>
                </th>
                <td>
                  <Items items={p.done} more={p.done_count} />
                </td>
                <td>
                  <Items items={p.doing} more={p.doing_count} />
                </td>
                <td>
                  <Items items={p.blocked} more={p.blocked_count} />
                </td>
                <td className="num nowrap">{p.spent_usd > 0 ? usd(p.spent_usd, 3) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
