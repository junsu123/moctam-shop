"use client";

import { Coffee, Maximize2, Presentation, Users } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";

import { OfficeView, type FocusReq } from "@/components/office3d/office-view";
import { useShell } from "@/components/shell";
import { StandupReport } from "@/components/standup-report";
import { Badge, Card, ErrorAlert, Loading, PageHeader, type Tone } from "@/components/ui/primitives";
import { useToast } from "@/components/ui/toast";
import { api, ApiError, type OfficeActivity, type OfficeScene, type Standup } from "@/lib/api";
import { ago, clock, when } from "@/lib/format";
import { DEPT, NODE } from "@/lib/labels";

const POLL_MS = 5000;
const ACTIVITY: Record<OfficeActivity, [string, Tone]> = {
  working: ["Đang làm việc", "info"],
  waiting: ["Chờ duyệt/review", "warn"],
  meeting: ["Đang họp giao ban", "success"],
  idle: ["Giải lao ở góc cà phê", "neutral"],
  away: ["Vắng (tạm dừng)", "neutral"],
};
const ORDER: OfficeActivity[] = ["working", "waiting", "meeting", "idle", "away"];

export default function OfficePage() {
  const { user } = useShell();
  const toast = useToast();
  const [data, setData] = useState<OfficeScene | null>(null);
  const [skew, setSkew] = useState(0);
  const [err, setErr] = useState("");
  const [live, setLive] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [focus, setFocus] = useState<FocusReq>({ where: "all", n: 0 });
  const [history, setHistory] = useState<Standup[] | null>(null);
  const [day, setDay] = useState<string | null>(null);
  const canAct = user.role === "owner" || user.role === "manager";

  const load = useCallback(() => {
    const sent = Date.now();
    return api<OfficeScene>("/office/scene")
      .then((d) => {
        setSkew(Date.parse(d.now) - (sent + Date.now()) / 2); // lệch đồng hồ máy chủ/trình duyệt, để đếm giờ họp đúng
        setData(d);
        setErr("");
      })
      .catch((x: unknown) => setErr(x instanceof ApiError ? x.message : "Không tải được văn phòng."));
  }, []);
  const loadHistory = useCallback(() => {
    api<Standup[]>("/office/standups")
      .then(setHistory)
      .catch(() => setHistory([]));
  }, []);

  useEffect(() => {
    void load();
    loadHistory();
    const t = setInterval(load, POLL_MS);
    // Có diễn biến mới (bước của agent, tin nhắn, giao ban…) thì tải lại ngay, gộp các sự kiện sát nhau
    let pending: ReturnType<typeof setTimeout> | undefined;
    const es = new EventSource("/api/v1/events/stream");
    es.onopen = () => setLive(true);
    es.onerror = () => setLive(false);
    es.onmessage = (m) => {
      clearTimeout(pending);
      pending = setTimeout(load, 400);
      if (String(m.data).includes("office.standup")) loadHistory();
    };
    return () => {
      clearInterval(t);
      clearTimeout(pending);
      es.close();
    };
  }, [load, loadHistory]);

  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const a of data?.agents ?? []) c[a.activity] = (c[a.activity] ?? 0) + 1;
    return c;
  }, [data]);
  const sel = data?.agents.find((a) => a.agent_key === selected) ?? null;
  const st = data?.standup ?? null;
  const shown = history?.find((h) => h.day === day) ?? history?.find((h) => h.status === "held") ?? null;

  async function holdNow() {
    try {
      await api("/office/standups", { method: "POST" });
      toast("Văn phòng bắt đầu họp giao ban.");
      setFocus((f) => ({ where: "meeting", n: f.n + 1 }));
      await load();
      loadHistory();
    } catch (x) {
      toast(x instanceof ApiError ? x.message : "Có lỗi, thử lại.", "error");
    }
  }

  const go = (where: FocusReq["where"]) => setFocus((f) => ({ where, n: f.n + 1 }));

  return (
    <>
      <PageHeader
        title="Văn phòng 3D"
        description="Mỗi nhân vật là một agent. Ai đang làm, ai sang bàn ai giao việc, ai nghỉ ở góc cà phê, ai đang họp: tất cả lấy từ việc và tin nhắn thật."
        actions={
          <span className={`live ${live ? "on" : "retry"}`} role="status">
            <span className="dot" aria-hidden="true" />
            {live ? "Đang cập nhật trực tiếp" : "Đang kết nối…"}
          </span>
        }
      />
      {err && <ErrorAlert>{err}</ErrorAlert>}
      <div className="o3-layout">
        <div className="o3-main">
          <div className="o3-toolbar row" role="toolbar" aria-label="Góc nhìn">
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => go("all")}>
              <Maximize2 size={14} aria-hidden="true" /> Toàn cảnh
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => go("meeting")}>
              <Presentation size={14} aria-hidden="true" /> Phòng họp
            </button>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => go("pantry")}>
              <Coffee size={14} aria-hidden="true" /> Góc cà phê
            </button>
            <span className="subtle xs">Kéo để xoay, cuộn để phóng to, bấm vào nhân vật để xem chi tiết.</span>
          </div>
          <OfficeView data={data} skew={skew} selected={selected} onSelect={setSelected} focus={focus}>
            {sel && (
              <div className="o3-pop" role="status">
                <b>{sel.display_name}</b>
                <Badge tone={ACTIVITY[sel.activity][1]}>{ACTIVITY[sel.activity][0]}</Badge>
                {sel.current && <Link href={`/viec/${sel.current.id}`}>{sel.current.title}</Link>}
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setSelected(null)} aria-label="Bỏ chọn">
                  ×
                </button>
              </div>
            )}
          </OfficeView>
        </div>

        <div className="o3-side" aria-label="Bảng điều khiển văn phòng">
          <Card
            title="Giao ban hằng ngày"
            actions={
              <Link href="/cai-dat?tab=van-phong" className="btn btn-ghost btn-sm">
                Đổi giờ
              </Link>
            }
          >
            {!data ? (
              <Loading what="giao ban" />
            ) : st?.active ? (
              <div className="stack o3-su">
                <Badge tone="success">Đang họp · còn {Math.max(0, Math.ceil((Date.parse(st.ends_at) - Date.parse(data.now)) / 60000))} phút</Badge>
                <p className="small">
                  {st.attendees.length} agent dự, bắt đầu {clock(st.started_at).slice(0, 5)}. Mỗi người báo cáo việc đã xong, đang làm, đang vướng.
                </p>
                <button type="button" className="btn btn-secondary btn-sm" onClick={() => go("meeting")}>
                  <Users size={14} aria-hidden="true" /> Xem phòng họp
                </button>
              </div>
            ) : (
              <div className="stack o3-su">
                {st?.status === "held" && (
                  <p className="small">
                    Hôm nay đã họp lúc {clock(st.started_at).slice(0, 5)} với {st.attendees.length} agent.
                  </p>
                )}
                {st?.status === "skipped" && <p className="small note">Hôm nay không họp: {st.report.reason}</p>}
                <p className="small muted">{data.next_standup_at ? `Buổi kế tiếp: ${when(data.next_standup_at)}` : "Giao ban đang tắt."}</p>
                {canAct && !st && (
                  <button type="button" className="btn btn-primary btn-sm" onClick={holdNow}>
                    <Users size={14} aria-hidden="true" /> Họp ngay
                  </button>
                )}
              </div>
            )}
          </Card>

          <Card title={sel ? sel.display_name : "Chi tiết agent"}>
            {!sel ? (
              <p className="muted small">Bấm vào một nhân vật trên cảnh hoặc trong danh sách bên dưới.</p>
            ) : (
              <div className="stack o3-sel">
                <div className="row">
                  <Badge tone={ACTIVITY[sel.activity][1]}>{ACTIVITY[sel.activity][0]}</Badge>
                  <span className="subtle xs">{DEPT[sel.department] ?? sel.department}</span>
                </div>
                {sel.current ? (
                  <p className="small">
                    Đang làm: <Link href={`/viec/${sel.current.id}`}>{sel.current.title}</Link>
                    {sel.current.graph_node && <span className="step-tag">{NODE[sel.current.graph_node] ?? sel.current.graph_node}</span>}
                  </p>
                ) : (
                  <p className="small muted">Không có việc đang chạy.</p>
                )}
                {sel.last_done && (
                  <p className="small">
                    Vừa xong: <Link href={`/viec/${sel.last_done.id}`}>{sel.last_done.title}</Link> <span className="subtle xs">({ago(sel.last_done.finished_at)})</span>
                  </p>
                )}
                <p className="xs muted">
                  {sel.queued} việc chờ làm · {sel.waiting} chờ duyệt/review · {sel.done_24h} xong trong 24 giờ
                </p>
                <div className="row">
                  <Link href={`/agent/${sel.agent_key}`} className="btn btn-secondary btn-sm">
                    Trang agent
                  </Link>
                  <button type="button" className="btn btn-ghost btn-sm" onClick={() => go({ agent: sel.agent_key })}>
                    Nhìn gần
                  </button>
                </div>
              </div>
            )}
          </Card>

          {data && (data.need_owner.approvals > 0 || data.need_owner.reviews > 0 || data.need_owner.failed > 0) && (
            <Card title="Cần anh/chị">
              <div className="need">
                {data.need_owner.approvals > 0 && (
                  <Link href="/phe-duyet">
                    <Badge tone="warn">{data.need_owner.approvals} việc chờ duyệt</Badge>
                  </Link>
                )}
                {data.need_owner.reviews > 0 && (
                  <Link href="/viec?tab=cho">
                    <Badge tone="warn">{data.need_owner.reviews} việc chờ review</Badge>
                  </Link>
                )}
                {data.need_owner.failed > 0 && (
                  <Link href="/viec?tab=loi">
                    <Badge tone="danger">{data.need_owner.failed} việc lỗi</Badge>
                  </Link>
                )}
              </div>
            </Card>
          )}

          <Card title="Đang diễn ra" flush>
            <ul className="kv">
              {ORDER.map((k) => (
                <li key={k}>
                  <span className="k">
                    <span className={`o3-dot ${k}`} aria-hidden="true" /> {ACTIVITY[k][0]}
                  </span>
                  <b>{counts[k] ?? 0}</b>
                </li>
              ))}
              <li>
                <span className="k muted">Trao đổi giữa agent (10 phút)</span>
                <b>{data?.interactions.length ?? 0}</b>
              </li>
            </ul>
          </Card>
        </div>
      </div>

      <div className="stack o3-below">
        <Card title="Danh sách agent" description="Cùng dữ liệu với cảnh 3D, dạng bảng." flush>
          {!data ? (
            <Loading what="danh sách" />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th scope="col">Agent</th>
                    <th scope="col">Phòng</th>
                    <th scope="col">Đang ở đâu</th>
                    <th scope="col">Việc</th>
                  </tr>
                </thead>
                <tbody>
                  {data.agents.map((a) => (
                    <tr key={a.agent_key} data-agent={a.agent_key} className={a.agent_key === selected ? "o3-row-sel" : ""}>
                      <th scope="row">
                        <button type="button" className="linklike" onClick={() => setSelected(a.agent_key)}>
                          {a.display_name}
                        </button>
                      </th>
                      <td>{DEPT[a.department] ?? a.department}</td>
                      <td>
                        <Badge tone={ACTIVITY[a.activity][1]}>{ACTIVITY[a.activity][0]}</Badge>
                      </td>
                      <td className="small">
                        {a.current ? <Link href={`/viec/${a.current.id}`}>{a.current.title}</Link> : a.last_done ? <span className="muted">Vừa xong: {a.last_done.title}</span> : <span className="subtle">—</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>

        <Card
          title="Biên bản giao ban"
          description="Tổng hợp tự động từ bảng việc lúc họp. Không gọi AI, không tốn ngân sách."
          actions={
            history && history.length > 1 ? (
              <label className="row xs">
                <span className="muted">Ngày</span>
                <select className="input" value={shown?.day ?? ""} onChange={(e) => setDay(e.target.value)} aria-label="Chọn ngày giao ban">
                  {history.map((h) => (
                    <option key={h.day} value={h.day}>
                      {h.day.split("-").reverse().join("/")}
                      {h.status === "skipped" ? " (không họp)" : ""}
                    </option>
                  ))}
                </select>
              </label>
            ) : undefined
          }
        >
          {!history ? <Loading what="biên bản" /> : shown ? <StandupReport s={shown} /> : <p className="muted">Chưa có buổi giao ban nào.</p>}
        </Card>
      </div>
    </>
  );
}
