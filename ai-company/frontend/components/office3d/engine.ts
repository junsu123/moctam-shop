// Bộ dựng cảnh văn phòng 3D: nhận dữ liệu thật từ /office/scene và quyết định mỗi nhân vật ở đâu, đi đâu, nói gì.
// Nguyên tắc: không bịa hoạt động. Nhân vật chỉ đi trao đổi khi có tin nhắn thật giữa hai agent; bong bóng nói chỉ chứa
// tên việc thật, kết quả thật, số liệu thật của buổi giao ban.
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { CSS2DRenderer } from "three/examples/jsm/renderers/CSS2DRenderer.js";

import type { OfficeAgent, OfficeInteraction, OfficeScene, StandupPerson } from "@/lib/api";
import { when } from "@/lib/format";
import { NODE } from "@/lib/labels";

import { Character, disposeSharedMaterials } from "./character";
import { assignDesks, besideSpot, DEPT_COLOR, meetingSeats, pantrySpots, route, type Spot } from "./layout";
import { buildDesk, buildWorld, type DeskMesh } from "./world";

export const MSG_TEXT: Record<string, string> = {
  task_request: "Giao việc",
  task_response: "Báo kết quả",
  knowledge_sharing: "Chia sẻ kiến thức",
  research_result: "Gửi kết quả nghiên cứu",
  review_request: "Nhờ review",
  approval_request: "Xin duyệt",
  error_report: "Báo lỗi",
  performance_report: "Báo cáo hiệu suất",
};
const FRESH_MS = 90_000; // tin nhắn mới hơn mức này mới diễn cảnh đi sang bàn (mở trang không phát lại chuyện cũ)
const CHAT_EVERY = 6.5; // giây giữa hai lần một người ở góc cà phê kể việc vừa xong

type Focus = "all" | "meeting" | "pantry" | { agent: string };
type Timer = { at: number; fn: () => void };
type State = { ch: Character; base: Spot; deskSpot: Spot; desk: DeskMesh; agent: OfficeAgent; visiting: boolean; queue: OfficeInteraction[] };

export type EngineOpts = { reduced: boolean; onSelect: (key: string | null) => void };

function sameSpot(a: Spot | null, b: Spot): boolean {
  return !!a && a.room === b.room && Math.abs(a.pos.x - b.pos.x) < 0.01 && Math.abs(a.pos.z - b.pos.z) < 0.01;
}

export function speakerLine(p: StandupPerson): string {
  const parts = [`Xong ${p.done_count}`, `đang làm ${p.doing_count}`, `vướng ${p.blocked_count}`];
  const first = p.done[0]?.title ?? p.doing[0]?.title;
  return `${parts.join(" · ")}${first ? `. ${p.done[0] ? "Đã xong" : "Đang làm"}: “${first}”` : ""}`;
}

export class OfficeEngine {
  private readonly renderer: THREE.WebGLRenderer;
  private readonly labels: CSS2DRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(42, 1, 0.5, 300);
  private readonly controls: OrbitControls;
  private readonly clock = new THREE.Timer();
  private readonly ro: ResizeObserver;
  private readonly tv: HTMLDivElement;
  private readonly desks = new THREE.Group();
  private readonly states = new Map<string, State>();
  private readonly seen = new Set<string>();
  private readonly timers: Timer[] = [];
  private readonly meeting = meetingSeats();
  private readonly pantry = pantrySpots();
  private data: OfficeScene | null = null;
  private skew = 0;
  private roster = "";
  private raf = 0;
  private t = 0;
  private nextChat = 3;
  private chatIdx = 0;
  private speaker = -1;
  private selected: string | null = null;
  private camAnim: { from: THREE.Vector3; to: THREE.Vector3; tFrom: THREE.Vector3; tTo: THREE.Vector3; t: number } | null = null;
  private down: { x: number; y: number } | null = null;
  private autoFit = true; // còn ở góc nhìn toàn cảnh mặc định: đổi kích thước khung thì canh lại cho vừa
  private hovered: string | null = null;
  private lastHover = 0;
  private far = false;

  constructor(
    private readonly host: HTMLElement,
    private readonly opts: EngineOpts,
  ) {
    this.renderer = new THREE.WebGLRenderer({ antialias: true });
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 1.5));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer.domElement.className = "o3-canvas";
    host.appendChild(this.renderer.domElement);
    this.labels = new CSS2DRenderer();
    this.labels.domElement.className = "o3-labels";
    host.appendChild(this.labels.domElement);

    this.scene.background = new THREE.Color("#E4EAE5");
    this.scene.add(new THREE.HemisphereLight("#FFFFFF", "#B8C4BA", 1.6));
    const sun = new THREE.DirectionalLight("#FFF6E8", 1.8);
    sun.position.set(-14, 30, 18);
    sun.castShadow = true;
    sun.shadow.mapSize.set(2048, 2048);
    Object.assign(sun.shadow.camera, { left: -28, right: 28, top: 20, bottom: -20, near: 1, far: 80 });
    sun.shadow.bias = -0.0005;
    this.scene.add(sun);

    const w = buildWorld();
    this.tv = w.tv;
    this.scene.add(w.group, this.desks);

    this.controls = new OrbitControls(this.camera, this.renderer.domElement);
    this.controls.target.set(0, 0, 0.5);
    this.controls.addEventListener("start", () => {
      this.autoFit = false;
      this.camAnim = null;
    });
    this.controls.enableDamping = true;
    this.controls.maxPolarAngle = 1.2;
    this.controls.minDistance = 8;
    this.controls.maxDistance = 90;
    this.controls.screenSpacePanning = false;
    this.controls.update();

    this.renderer.domElement.addEventListener("pointerdown", this.onDown);
    this.renderer.domElement.addEventListener("pointerup", this.onUp);
    this.renderer.domElement.addEventListener("pointermove", this.onMove);
    this.renderer.domElement.addEventListener("pointerleave", this.onLeave);
    this.ro = new ResizeObserver(() => this.resize());
    this.ro.observe(host);
    this.resize();
    this.loop();
  }

  // ------------------------------------------------------------ dữ liệu
  update(data: OfficeScene, skewMs: number) {
    const first = !this.data;
    this.data = data;
    this.skew = skewMs;
    const roster = data.agents.map((a) => `${a.agent_key}:${a.department}`).join("|");
    if (roster !== this.roster) this.rebuild(data.agents);
    const now = Date.now() + this.skew;

    const st = data.standup;
    const attendees = st?.active ? st.attendees : [];
    const idle = data.agents.filter((a) => a.activity === "idle");
    for (const a of data.agents) {
      const s = this.states.get(a.agent_key)!;
      s.agent = a;
      s.ch.activity = a.activity;
      const desk = s.deskSpot;
      let base = desk;
      if (a.activity === "meeting") base = this.meeting[Math.min(attendees.indexOf(a.agent_key), this.meeting.length - 1)] ?? desk;
      if (a.activity === "idle") base = this.pantry[idle.indexOf(a) % this.pantry.length];
      s.base = base;
      const away = a.activity === "away";
      s.ch.setVisible(!away);
      s.desk.sign.visible = away;
      (s.desk.sign.element as HTMLDivElement).textContent = a.state === "disabled" ? "Đã tắt" : "Tạm dừng";
      if (away || first || !s.ch.spot) {
        s.ch.place(base);
      } else if (!s.visiting && !sameSpot(s.ch.spot, base)) {
        s.ch.walk(base, route(s.ch.spot, base));
      }
      const [txt, tone] = statusOf(a);
      s.ch.setStatus(txt, tone);
      s.desk.screen.emissive.set(a.activity === "working" ? "#2F9A63" : a.activity === "waiting" ? "#B07A1A" : "#000000");
      s.desk.screen.color.set(a.activity === "working" || a.activity === "waiting" ? "#DFF5E7" : "#1A2128");
    }

    for (const m of [...data.interactions].reverse()) {
      if (this.seen.has(m.id)) continue;
      this.seen.add(m.id);
      if (now - Date.parse(m.at) > FRESH_MS) continue;
      const s = this.states.get(m.from);
      if (!s || !this.states.has(m.to)) continue;
      if (s.visiting) s.queue.push(m);
      else this.visit(s, m);
    }
  }

  private rebuild(agents: OfficeAgent[]) {
    this.roster = agents.map((a) => `${a.agent_key}:${a.department}`).join("|");
    const seats = assignDesks(agents);
    for (const [k, s] of this.states) {
      this.scene.remove(s.ch.root);
      s.ch.dispose();
      this.states.delete(k);
    }
    disposeGroup(this.desks);
    for (const a of agents) {
      const seat = seats.get(a.agent_key)!;
      const desk = buildDesk(seat.desk);
      this.desks.add(desk.group);
      const ch = new Character({
        key: a.agent_key,
        name: a.display_name,
        department: a.department,
        kind: a.kind,
        color: DEPT_COLOR[a.department] ?? "#6B7280",
      });
      ch.reduced = this.opts.reduced;
      this.scene.add(ch.root);
      this.states.set(a.agent_key, { ch, base: seat.spot, deskSpot: seat.spot, desk, agent: a, visiting: false, queue: [] });
    }
    if (this.selected) this.states.get(this.selected)?.ch.setSelected(true);
  }

  /** Người gửi đi tới chỗ người nhận, nói việc thật (loại tin + tên việc), rồi quay về. */
  private visit(s: State, m: OfficeInteraction) {
    const r = this.states.get(m.to)!;
    const text = `${MSG_TEXT[m.type] ?? m.type} cho ${r.agent.display_name}${m.task_title ? `: “${m.task_title}”` : ""}`;
    const away = s.agent.activity === "away" || s.agent.activity === "meeting" || r.agent.activity === "away";
    if (away || this.opts.reduced || !s.ch.spot) {
      if (!away) s.ch.say(text, 6000, this.t * 1000, "msg");
      return;
    }
    s.visiting = true;
    const target = besideSpot(r.ch.spot ?? r.base);
    s.ch.walk(target, route(s.ch.spot, target), () => {
      s.ch.say(text, 5200, this.t * 1000, "msg");
      if (m.status === "delivered") this.after(1.6, () => r.ch.say("Đã nhận việc", 2600, this.t * 1000, "ok"));
      this.after(5.6, () => {
        const back = s.base;
        s.ch.walk(back, route(s.ch.spot!, back), () => {
          s.visiting = false;
          const next = s.queue.shift();
          if (next) this.visit(s, next);
        });
      });
    });
  }

  private after(sec: number, fn: () => void) {
    this.timers.push({ at: this.t + sec, fn });
  }

  // ------------------------------------------------------------ chọn, camera
  select(key: string | null) {
    if (this.selected) this.states.get(this.selected)?.ch.setSelected(false);
    this.selected = key;
    if (key) this.states.get(key)?.ch.setSelected(true);
  }

  focus(f: Focus) {
    let target: THREE.Vector3;
    let pos: THREE.Vector3;
    this.autoFit = f === "all";
    if (f === "all") {
      [pos, target] = this.fitAll();
    } else if (f === "meeting") {
      target = new THREE.Vector3(-4, 0, 8.5);
      pos = new THREE.Vector3(-4, 12, 21);
    } else if (f === "pantry") {
      target = new THREE.Vector3(14, 0, 8);
      pos = new THREE.Vector3(14, 12, 21);
    } else {
      const s = this.states.get(f.agent);
      if (!s) return;
      target = s.ch.root.position.clone();
      pos = target.clone().add(new THREE.Vector3(0, 8, 9.5));
    }
    if (this.opts.reduced) {
      this.controls.target.copy(target);
      this.camera.position.copy(pos);
      return;
    }
    this.camAnim = { from: this.camera.position.clone(), to: pos, tFrom: this.controls.target.clone(), tTo: target, t: 0 };
  }

  /** Góc nhìn toàn cảnh vừa khít khung vẽ (theo tỉ lệ khung). */
  private fitAll(): [THREE.Vector3, THREE.Vector3] {
    const el = (62 * Math.PI) / 180;
    const vHalf = THREE.MathUtils.degToRad(this.camera.fov / 2);
    const hHalf = Math.atan(Math.tan(vHalf) * this.camera.aspect);
    const dW = 25.5 / Math.tan(hHalf) + 2; // bề ngang 48 m + lề
    const dD = 15.5 / Math.tan(vHalf); // bề sâu 28 m nhìn nghiêng
    const d = Math.max(dW, dD);
    const target = new THREE.Vector3(0, 0, 1.5);
    return [target.clone().add(new THREE.Vector3(0, Math.sin(el) * d, Math.cos(el) * d)), target];
  }

  private pick(e: PointerEvent): string | null {
    const rect = this.renderer.domElement.getBoundingClientRect();
    const p = new THREE.Vector2(((e.clientX - rect.left) / rect.width) * 2 - 1, -((e.clientY - rect.top) / rect.height) * 2 + 1);
    const ray = new THREE.Raycaster();
    ray.setFromCamera(p, this.camera);
    const roots = [...this.states.values()].filter((s) => s.ch.root.visible).map((s) => s.ch.root);
    let o: THREE.Object3D | null = ray.intersectObjects(roots, true)[0]?.object ?? null;
    while (o && !o.userData.agentKey) o = o.parent;
    return (o?.userData.agentKey as string | undefined) ?? null;
  }

  private onMove = (e: PointerEvent) => {
    const now = performance.now();
    if (now - this.lastHover < 90 || e.buttons) return;
    this.lastHover = now;
    const k = this.pick(e);
    if (k === this.hovered) return;
    if (this.hovered) this.states.get(this.hovered)?.ch.setHover(false);
    this.hovered = k;
    if (k) this.states.get(k)?.ch.setHover(true);
    this.renderer.domElement.classList.toggle("o3-pointer", !!k);
  };

  private onLeave = () => {
    if (this.hovered) this.states.get(this.hovered)?.ch.setHover(false);
    this.hovered = null;
  };

  private onDown = (e: PointerEvent) => {
    this.down = { x: e.clientX, y: e.clientY };
  };

  private onUp = (e: PointerEvent) => {
    if (!this.down || Math.hypot(e.clientX - this.down.x, e.clientY - this.down.y) > 6) return;
    this.opts.onSelect(this.pick(e));
  };

  // ------------------------------------------------------------ vòng vẽ
  private resize() {
    const w = Math.max(1, this.host.clientWidth);
    const h = Math.max(1, this.host.clientHeight);
    this.renderer.setSize(w, h, false);
    this.labels.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    if (this.autoFit && !this.camAnim) {
      const [pos, target] = this.fitAll();
      this.camera.position.copy(pos);
      this.controls.target.copy(target);
    }
  }

  private loop = () => {
    this.raf = requestAnimationFrame(this.loop);
    this.clock.update();
    const dt = Math.min(this.clock.getDelta(), 0.1);
    this.t += dt;
    for (let i = this.timers.length - 1; i >= 0; i--) {
      if (this.timers[i].at <= this.t) {
        const [x] = this.timers.splice(i, 1);
        x.fn();
      }
    }
    this.coffeeChat();
    this.standup();
    for (const s of this.states.values()) s.ch.update(dt, this.t);
    if (this.camAnim) {
      const a = this.camAnim;
      a.t = Math.min(1, a.t + dt / 0.9);
      const k = 1 - Math.pow(1 - a.t, 3);
      this.camera.position.lerpVectors(a.from, a.to, k);
      this.controls.target.lerpVectors(a.tFrom, a.tTo, k);
      if (a.t >= 1) this.camAnim = null;
    }
    this.controls.update();
    const far = this.camera.position.distanceTo(this.controls.target) > 36; // nhìn xa: nhãn tên thu thành chấm màu
    if (far !== this.far) {
      this.far = far;
      this.labels.domElement.classList.toggle("o3-far", far);
    }
    this.renderer.render(this.scene, this.camera);
    this.labels.render(this.scene, this.camera);
  };

  /** Ở góc cà phê, lần lượt từng người kể việc thật vừa làm xong. */
  private coffeeChat() {
    if (this.t < this.nextChat || !this.data) return;
    this.nextChat = this.t + CHAT_EVERY;
    const at = [...this.states.values()].filter(
      (s) => s.agent.activity === "idle" && s.agent.last_done && !s.visiting && !s.ch.walking && !s.ch.speaking && s.ch.spot?.room === "pantry",
    );
    if (!at.length) return;
    const s = at[this.chatIdx++ % at.length];
    s.ch.say(`Vừa xong: “${s.agent.last_done!.title}”`, 5000, this.t * 1000, "chat");
  }

  /** Phòng họp: màn hình đếm giờ; lần lượt từng người báo cáo theo biên bản giao ban (số liệu thật). */
  private standup() {
    const d = this.data;
    if (!d) return;
    const now = Date.now() + this.skew;
    const st = d.standup;
    if (st?.active && st.report.people) {
      const start = Date.parse(st.started_at);
      const end = Date.parse(st.ends_at);
      const left = Math.max(0, Math.ceil((end - now) / 60000));
      const people = st.report.people.filter((p) => st.attendees.includes(p.agent_key));
      const slot = (end - start) / Math.max(1, people.length);
      const idx = Math.min(people.length - 1, Math.floor((now - start) / slot));
      this.setTv(`Giao ban · còn ${left} phút`, people[idx] ? `Đang báo cáo: ${people[idx].display_name}` : "");
      if (idx !== this.speaker && people[idx]) {
        this.speaker = idx;
        const s = this.states.get(people[idx].agent_key);
        if (s?.agent.activity === "meeting") s.ch.say(speakerLine(people[idx]), Math.min(slot, 60000), this.t * 1000, "meet");
      }
      return;
    }
    this.speaker = -1;
    const next = d.next_standup_at ? new Date(d.next_standup_at) : null;
    this.setTv("Phòng họp trống", next ? `Giao ban kế tiếp: ${when(next)}` : "Chưa đặt lịch giao ban");
  }

  private tvText = "";
  private setTv(a: string, b: string) {
    const v = `${a}\n${b}`;
    if (v === this.tvText) return;
    this.tvText = v;
    this.tv.replaceChildren(Object.assign(document.createElement("b"), { textContent: a }), Object.assign(document.createElement("span"), { textContent: b }));
  }

  dispose() {
    cancelAnimationFrame(this.raf);
    this.ro.disconnect();
    this.renderer.domElement.removeEventListener("pointerdown", this.onDown);
    this.renderer.domElement.removeEventListener("pointerup", this.onUp);
    this.renderer.domElement.removeEventListener("pointermove", this.onMove);
    this.renderer.domElement.removeEventListener("pointerleave", this.onLeave);
    this.controls.dispose();
    for (const s of this.states.values()) s.ch.dispose();
    disposeGroup(this.scene);
    disposeSharedMaterials();
    this.renderer.dispose();
    this.renderer.domElement.remove();
    this.labels.domElement.remove();
  }
}

function statusOf(a: OfficeAgent): [string, string] {
  switch (a.activity) {
    case "working":
      return [a.current?.graph_node ? `Đang làm · ${NODE[a.current.graph_node] ?? a.current.graph_node}` : "Đang làm", "work"];
    case "waiting":
      return ["Chờ duyệt/review", "wait"];
    case "meeting":
      return ["Đang họp", "meet"];
    case "away":
      return ["Vắng", "away"];
    default:
      return ["Giải lao", "idle"];
  }
}

function disposeGroup(g: THREE.Object3D) {
  const kids = [...g.children];
  for (const k of kids) {
    k.traverse((o) => {
      if (o instanceof THREE.Mesh) {
        o.geometry.dispose();
        const m = o.material;
        if (m instanceof THREE.Material && !m.userData.shared) m.dispose(); // vật liệu dùng chung giải phóng ở dispose()
      }
      if ("element" in o && o.element instanceof HTMLElement) o.element.remove();
    });
    g.remove(k);
  }
}
