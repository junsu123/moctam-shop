"use client";

import { useEffect, useRef, useState } from "react";

import type { OfficeScene } from "@/lib/api";

import type { OfficeEngine } from "./engine";

export type FocusReq = { where: "all" | "meeting" | "pantry" | { agent: string }; n: number };

/** Khung vẽ 3D. three.js chỉ tải khi mở trang này (import động), không làm nặng các trang khác. */
export function OfficeView({
  data,
  skew,
  selected,
  onSelect,
  focus,
  children,
}: {
  data: OfficeScene | null;
  skew: number;
  selected: string | null;
  onSelect: (key: string | null) => void;
  focus: FocusReq;
  children?: React.ReactNode;
}) {
  const host = useRef<HTMLDivElement>(null);
  const engine = useRef<OfficeEngine | null>(null);
  const select = useRef(onSelect);
  const [failed, setFailed] = useState(false);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    select.current = onSelect;
  }, [onSelect]);

  useEffect(() => {
    let alive = true;
    const el = host.current;
    if (!el) return;
    import("./engine")
      .then(({ OfficeEngine }) => {
        if (!alive) return;
        try {
          const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
          engine.current = new OfficeEngine(el, { reduced, onSelect: (k) => select.current(k) });
          setReady(true);
        } catch {
          setFailed(true); // máy/trình duyệt không bật được WebGL
        }
      })
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
      engine.current?.dispose();
      engine.current = null;
    };
  }, []);

  useEffect(() => {
    if (ready && data) engine.current?.update(data, skew);
  }, [ready, data, skew]);

  useEffect(() => {
    if (ready) engine.current?.select(selected);
  }, [ready, selected]);

  useEffect(() => {
    if (ready && focus.n > 0) engine.current?.focus(focus.where);
  }, [ready, focus]);

  if (failed) {
    return (
      <div className="o3-stage o3-failed" role="alert">
        Trình duyệt hoặc card đồ họa không bật được WebGL nên không vẽ được văn phòng 3D. Danh sách agent bên dưới vẫn cập nhật trực tiếp.
      </div>
    );
  }
  return (
    <div className="o3-stage" ref={host} role="img" aria-label="Văn phòng 3D: các agent làm việc, họp và nghỉ giải lao theo dữ liệu thật">
      {!ready && <div className="o3-loading">Đang dựng văn phòng…</div>}
      {children}
    </div>
  );
}
