// Nhân vật hoạt hình 3D tự dựng từ khối cơ bản (không tải mô hình ngoài, không dùng nhân vật có bản quyền).
// Mỗi agent một nhân vật: áo theo màu phòng ban, kiểu tóc/màu tóc/màu da suy ra từ mã agent (cố định giữa các lần mở trang).
import * as THREE from "three";
import { CSS2DObject } from "three/examples/jsm/renderers/CSS2DRenderer.js";

import type { Spot, Vec } from "./layout";

export type CharInfo = { key: string; name: string; department: string; kind: string; color: string };

const SKIN = ["#F6D2B8", "#EBC09E", "#D9A47E", "#C58C64", "#F2C9A5"];
const HAIR = ["#2B2118", "#4A3423", "#1C1C22", "#6B4A2E", "#8C5A3C", "#3B2F2A", "#5A5F66"];
const STYLES = ["cap", "bun", "spiky", "side", "long"] as const;
const WALK_SPEED = 2.4; // m/s
const SCALE = 0.82;
const SEAT_Y = 0.5; // mặt ghế

function hash(s: string): number {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) h = Math.imul(h ^ s.charCodeAt(i), 16777619);
  return h >>> 0;
}

const matCache = new Map<string, THREE.MeshStandardMaterial>();
export function mat(color: string, opts: { rough?: number; emissive?: string } = {}): THREE.MeshStandardMaterial {
  const k = `${color}|${opts.rough ?? 0.8}|${opts.emissive ?? ""}`;
  let m = matCache.get(k);
  if (!m) {
    m = new THREE.MeshStandardMaterial({ color, roughness: opts.rough ?? 0.8, metalness: 0, emissive: opts.emissive ?? "#000000" });
    m.userData.shared = true;
    matCache.set(k, m);
  }
  return m;
}
export function disposeSharedMaterials() {
  for (const m of matCache.values()) m.dispose();
  matCache.clear();
}

function mesh(geo: THREE.BufferGeometry, m: THREE.Material, x = 0, y = 0, z = 0): THREE.Mesh {
  const o = new THREE.Mesh(geo, m);
  o.position.set(x, y, z);
  o.castShadow = true;
  return o;
}

function label(cls: string): { obj: CSS2DObject; el: HTMLDivElement } {
  const el = document.createElement("div");
  el.className = cls;
  const obj = new CSS2DObject(el);
  return { obj, el };
}

export class Character {
  readonly info: CharInfo;
  readonly root = new THREE.Group();
  private readonly body = new THREE.Group();
  private readonly legL = new THREE.Group();
  private readonly legR = new THREE.Group();
  private readonly armL = new THREE.Group();
  private readonly armR = new THREE.Group();
  private readonly head = new THREE.Group();
  private readonly cup: THREE.Mesh;
  private readonly ring: THREE.Mesh;
  private readonly nameTag: { obj: CSS2DObject; el: HTMLDivElement };
  private readonly statusEl: HTMLSpanElement;
  private readonly bubble: { obj: CSS2DObject; el: HTMLDivElement };
  private path: Vec[] = [];
  private bubbleUntil = 0;
  private phase: number;
  /** Chỗ hiện tại (đã tới hoặc đang đi tới). */
  spot: Spot | null = null;
  pose: "sit" | "stand" = "stand";
  activity = "idle";
  reduced = false;
  onArrive: (() => void) | null = null;

  constructor(info: CharInfo) {
    this.info = info;
    const h = hash(info.key);
    this.phase = (h % 1000) / 160;
    const skin = mat(SKIN[h % SKIN.length]);
    const hair = mat(HAIR[(h >>> 3) % HAIR.length]);
    const shirt = mat(info.color);
    const pants = mat("#3A4048");
    const dark = mat("#1D2126", { rough: 0.4 });
    const style = STYLES[(h >>> 7) % STYLES.length];

    this.root.add(this.body);
    this.body.scale.setScalar(SCALE);
    this.root.userData.agentKey = info.key;

    // chân: trục xoay ở hông
    for (const [leg, x] of [
      [this.legL, -0.17],
      [this.legR, 0.17],
    ] as const) {
      leg.position.set(x, 0.78, 0);
      leg.add(mesh(new THREE.CapsuleGeometry(0.13, 0.42, 4, 10), pants, 0, -0.38, 0));
      leg.add(mesh(new THREE.SphereGeometry(0.15, 12, 8, 0, Math.PI * 2, 0, Math.PI / 2), dark, 0, -0.72, 0.05));
      this.body.add(leg);
    }
    // thân + cổ áo
    const torso = mesh(new THREE.CapsuleGeometry(0.34, 0.42, 6, 14), shirt, 0, 1.12, 0);
    torso.scale.set(1, 1, 0.82);
    this.body.add(torso);
    if (info.kind === "executive") {
      this.body.add(mesh(new THREE.BoxGeometry(0.1, 0.42, 0.04), mat("#B8322A"), 0, 1.18, 0.29)); // cà vạt
    } else if (info.kind === "director") {
      this.body.add(mesh(new THREE.TorusGeometry(0.22, 0.06, 8, 18), mat("#F2F2F2"), 0, 1.5, 0).rotateX(Math.PI / 2)); // khăn cổ
      this.body.add(mesh(new THREE.BoxGeometry(0.14, 0.18, 0.03), mat("#F5C542", { rough: 0.4 }), 0.17, 1.22, 0.28)); // thẻ tên
    }
    // tay: trục ở vai
    for (const [arm, x] of [
      [this.armL, -0.44],
      [this.armR, 0.44],
    ] as const) {
      arm.position.set(x, 1.42, 0);
      arm.add(mesh(new THREE.CapsuleGeometry(0.1, 0.4, 4, 10), shirt, 0, -0.26, 0));
      arm.add(mesh(new THREE.SphereGeometry(0.11, 10, 8), skin, 0, -0.55, 0));
      this.body.add(arm);
    }
    this.cup = mesh(new THREE.CylinderGeometry(0.1, 0.08, 0.2, 12), mat("#FFFFFF", { rough: 0.3 }), 0, -0.62, 0.12);
    this.cup.add(mesh(new THREE.CylinderGeometry(0.085, 0.085, 0.02, 12), mat("#6B3E1F"), 0, 0.09, 0));
    this.armR.add(this.cup);
    // đầu to kiểu chibi
    this.head.position.set(0, 1.98, 0);
    this.head.add(mesh(new THREE.SphereGeometry(0.5, 24, 18), skin));
    for (const x of [-0.17, 0.17]) {
      this.head.add(mesh(new THREE.SphereGeometry(0.065, 10, 8), dark, x, 0.02, 0.45));
      this.head.add(mesh(new THREE.SphereGeometry(0.02, 6, 6), mat("#FFFFFF"), x + 0.02, 0.05, 0.505));
      const blush = mesh(new THREE.SphereGeometry(0.07, 10, 8), mat("#F29C9C"), x * 1.6, -0.12, 0.4);
      blush.scale.set(1, 0.55, 0.4);
      this.head.add(blush);
    }
    const mouth = mesh(new THREE.TorusGeometry(0.07, 0.016, 6, 12, Math.PI), mat("#7A3B32"), 0, -0.13, 0.47);
    mouth.rotation.z = Math.PI;
    this.head.add(mouth);
    this.addHair(style, hair);
    this.body.add(this.head);

    // vòng chọn dưới chân
    this.ring = new THREE.Mesh(new THREE.RingGeometry(0.55, 0.68, 32), new THREE.MeshBasicMaterial({ color: "#23704D", transparent: true, opacity: 0.9 }));
    this.ring.rotation.x = -Math.PI / 2;
    this.ring.position.y = 0.03;
    this.ring.visible = false;
    this.root.add(this.ring);

    // nhãn tên + trạng thái, bong bóng lời nói
    this.nameTag = label("o3-tag");
    const nameEl = document.createElement("b");
    nameEl.textContent = info.name.replace(/^Giám đốc /, "GĐ ");
    this.statusEl = document.createElement("span");
    this.nameTag.el.append(nameEl, this.statusEl);
    this.nameTag.obj.position.set(0, 2.25, 0);
    this.nameTag.obj.center.set(0.5, 1);
    this.root.add(this.nameTag.obj);
    this.bubble = label("o3-bubble");
    this.bubble.obj.position.set(0, 2.75, 0);
    this.bubble.obj.center.set(0.5, 1);
    this.bubble.obj.visible = false;
    this.root.add(this.bubble.obj);
  }

  private addHair(style: (typeof STYLES)[number], hair: THREE.Material) {
    const cap = mesh(new THREE.SphereGeometry(0.53, 24, 14, 0, Math.PI * 2, 0, Math.PI * 0.42), hair, 0, 0.03, -0.02);
    cap.rotation.x = -0.25;
    this.head.add(cap);
    if (style === "bun") this.head.add(mesh(new THREE.SphereGeometry(0.2, 14, 10), hair, 0, 0.5, -0.25));
    if (style === "spiky")
      for (let i = 0; i < 5; i++) {
        const c = mesh(new THREE.ConeGeometry(0.1, 0.3, 8), hair, -0.28 + i * 0.14, 0.5, 0.05);
        c.rotation.z = (i - 2) * -0.22;
        this.head.add(c);
      }
    if (style === "side") {
      const f = mesh(new THREE.SphereGeometry(0.2, 12, 8), hair, 0.22, 0.32, 0.32);
      f.scale.set(1.4, 0.6, 0.7);
      this.head.add(f);
    }
    if (style === "long") {
      const back = mesh(new THREE.CapsuleGeometry(0.42, 0.35, 6, 14), hair, 0, -0.18, -0.2);
      back.scale.set(1.08, 1, 0.6);
      this.head.add(back);
    }
  }

  setStatus(text: string, tone: string) {
    this.statusEl.textContent = text;
    this.nameTag.el.dataset.tone = tone;
  }

  setHover(on: boolean) {
    this.nameTag.el.classList.toggle("hover", on);
  }

  setSelected(on: boolean) {
    this.ring.visible = on;
    this.nameTag.el.classList.toggle("sel", on);
  }

  setVisible(on: boolean) {
    this.root.visible = on;
    this.nameTag.obj.visible = on;
    if (!on) this.bubble.obj.visible = false;
  }

  say(text: string, ms: number, now: number, tone = "") {
    this.bubble.el.textContent = text;
    this.bubble.el.dataset.tone = tone;
    this.bubble.obj.visible = this.root.visible;
    this.bubbleUntil = now + ms;
  }

  get speaking(): boolean {
    return this.bubble.obj.visible;
  }

  get walking(): boolean {
    return this.path.length > 0;
  }

  /** Đặt ngay vào chỗ (lần đầu, hoặc chế độ giảm chuyển động). */
  place(spot: Spot) {
    this.spot = spot;
    this.path = [];
    this.root.position.set(spot.pos.x, 0, spot.pos.z);
    this.root.rotation.y = spot.face;
    this.setPose(spot.pose);
  }

  /** Đi theo `points` tới `spot`. */
  walk(spot: Spot, points: Vec[], onArrive: (() => void) | null = null) {
    this.onArrive = onArrive;
    if (this.reduced || points.length === 0) {
      this.place(spot);
      onArrive?.();
      this.onArrive = null;
      return;
    }
    this.spot = spot;
    this.path = points.slice();
    this.setPose("stand");
  }

  private setPose(p: "sit" | "stand") {
    this.pose = p;
    const sit = p === "sit";
    this.body.position.y = sit ? SEAT_Y + 0.04 - 0.78 * SCALE : 0;
    this.legL.rotation.x = this.legR.rotation.x = sit ? -Math.PI / 2 : 0;
    this.body.position.z = sit ? -0.08 : 0;
    this.armL.rotation.x = this.armR.rotation.x = 0;
  }

  update(dt: number, t: number) {
    if (this.bubble.obj.visible && t > this.bubbleUntil) this.bubble.obj.visible = false;
    const idleCup = this.activity === "idle" && !this.walking;
    this.cup.visible = idleCup && this.pose === "stand";
    if (this.path.length) {
      const target = this.path[0];
      const p = this.root.position;
      const dx = target.x - p.x;
      const dz = target.z - p.z;
      const d = Math.hypot(dx, dz);
      const step = WALK_SPEED * dt;
      if (d <= step) {
        p.x = target.x;
        p.z = target.z;
        this.path.shift();
        if (!this.path.length && this.spot) {
          this.root.rotation.y = this.spot.face;
          this.setPose(this.spot.pose);
          const cb = this.onArrive;
          this.onArrive = null;
          cb?.();
        }
      } else {
        p.x += (dx / d) * step;
        p.z += (dz / d) * step;
        const want = Math.atan2(dx, dz);
        let diff = want - this.root.rotation.y;
        diff = Math.atan2(Math.sin(diff), Math.cos(diff));
        this.root.rotation.y += diff * Math.min(1, dt * 10);
      }
      // dáng đi: vung tay chân + nhún
      const s = Math.sin(t * 9 + this.phase);
      this.legL.rotation.x = s * 0.6;
      this.legR.rotation.x = -s * 0.6;
      this.armL.rotation.x = -s * 0.5;
      this.armR.rotation.x = s * 0.5;
      this.body.position.y = Math.abs(Math.cos(t * 9 + this.phase)) * 0.05;
      return;
    }
    if (this.reduced) return;
    const w = t * 1.6 + this.phase;
    this.head.rotation.z = Math.sin(w * 0.7) * 0.04;
    if (this.pose === "sit" && this.activity === "working") {
      // gõ phím
      this.armL.rotation.x = -1.1 + Math.sin(t * 14 + this.phase) * 0.12;
      this.armR.rotation.x = -1.1 + Math.sin(t * 14 + this.phase + 1.7) * 0.12;
      this.head.rotation.x = 0.12;
    } else if (this.pose === "sit" && this.activity === "meeting" && this.speaking) {
      this.armR.rotation.x = -0.9 + Math.sin(t * 3) * 0.3; // đang trình bày
      this.armL.rotation.x = 0;
      this.head.rotation.x = 0;
    } else if (this.pose === "stand" && this.activity === "idle") {
      this.armR.rotation.x = -1.2 + Math.sin(w * 0.25) * 0.1; // cầm cốc cà phê
      this.armL.rotation.x = 0;
      this.body.position.y = Math.sin(w) * 0.012;
      this.head.rotation.x = 0;
    } else if (this.speaking) {
      this.armR.rotation.x = -0.7 + Math.sin(t * 4) * 0.35; // vừa nói vừa minh họa
      this.head.rotation.x = 0;
    } else {
      this.armL.rotation.x = this.pose === "sit" ? -0.5 : 0;
      this.armR.rotation.x = this.pose === "sit" ? -0.5 : 0;
      this.head.rotation.x = this.activity === "waiting" ? -0.08 : 0;
    }
  }

  dispose() {
    this.root.traverse((o) => {
      if (o instanceof THREE.Mesh) {
        o.geometry.dispose();
        if (o.material instanceof THREE.Material && !o.material.userData.shared) o.material.dispose();
      }
    });
    this.nameTag.el.remove();
    this.bubble.el.remove();
  }
}
