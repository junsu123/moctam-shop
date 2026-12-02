// Phần tĩnh của văn phòng: sàn, tường, cửa, bàn ghế, phòng họp, góc cà phê, cây xanh. Đồ trang trí không mang dữ liệu.
import * as THREE from "three";
import { CSS2DObject } from "three/examples/jsm/renderers/CSS2DRenderer.js";

import { mat } from "./character";
import { BACK, COUNTER, type Desk, doorIn, FRONT, MEETING_TABLE, PANTRY_TABLES, ROOMS, SOFA, SPAN } from "./layout";

const WALL_H = 1.15;
const DOOR_W = 2.6;
const T = 0.18; // độ dày tường

function box(w: number, h: number, d: number, m: THREE.Material, x: number, y: number, z: number, shadow = true): THREE.Mesh {
  const o = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), m);
  o.position.set(x, y, z);
  o.castShadow = shadow;
  o.receiveShadow = true;
  return o;
}

function cyl(rt: number, rb: number, h: number, m: THREE.Material, x: number, y: number, z: number, seg = 16): THREE.Mesh {
  const o = new THREE.Mesh(new THREE.CylinderGeometry(rt, rb, h, seg), m);
  o.position.set(x, y, z);
  o.castShadow = true;
  o.receiveShadow = true;
  return o;
}

/** Tường chạy theo trục x (z cố định) có thể chừa các khoảng cửa. */
function wallX(g: THREE.Group, x0: number, x1: number, z: number, h: number, m: THREE.Material, gaps: number[] = []) {
  const cuts = gaps.map((c) => [c - DOOR_W / 2, c + DOOR_W / 2]).sort((a, b) => a[0] - b[0]);
  let s = x0;
  for (const [a, b] of [...cuts, [x1, x1]]) {
    if (a > s + 0.01) g.add(box(a - s, h, T, m, (s + a) / 2, h / 2, z));
    s = Math.max(s, b);
  }
}
function wallZ(g: THREE.Group, z0: number, z1: number, x: number, h: number, m: THREE.Material) {
  g.add(box(T, h, z1 - z0, m, x, h / 2, (z0 + z1) / 2));
}

function plant(g: THREE.Group, x: number, z: number, s = 1) {
  g.add(cyl(0.28 * s, 0.22 * s, 0.45 * s, mat("#C9A27E"), x, 0.225 * s, z));
  const leaves = new THREE.Mesh(new THREE.IcosahedronGeometry(0.55 * s, 0), mat("#4E9A5E"));
  leaves.position.set(x, 0.85 * s, z);
  leaves.castShadow = true;
  g.add(leaves);
  const top = new THREE.Mesh(new THREE.IcosahedronGeometry(0.35 * s, 0), mat("#5FB06F"));
  top.position.set(x + 0.12, 1.25 * s, z - 0.05);
  top.castShadow = true;
  g.add(top);
}

export function chair(x: number, z: number, face: number, color = "#2F3A44"): THREE.Group {
  const g = new THREE.Group();
  g.position.set(x, 0, z);
  g.rotation.y = face;
  const c = mat(color);
  g.add(cyl(0.05, 0.05, 0.4, mat("#6B7280"), 0, 0.2, 0, 8));
  g.add(box(0.62, 0.1, 0.6, c, 0, 0.44, 0));
  g.add(box(0.62, 0.62, 0.1, c, 0, 0.78, -0.3));
  return g;
}

function signLabel(text: string, cls: string, x: number, y: number, z: number): CSS2DObject {
  const el = document.createElement("div");
  el.className = cls;
  el.textContent = text;
  const o = new CSS2DObject(el);
  o.position.set(x, y, z);
  return o;
}

export type World = { group: THREE.Group; tv: HTMLDivElement };

export function buildWorld(): World {
  const g = new THREE.Group();
  // sàn chung (hành lang) + sàn từng phòng
  const base = new THREE.Mesh(new THREE.PlaneGeometry(SPAN.x1 - SPAN.x0 + 4, BACK.z0 * -2 + 4), mat("#D7DCD6"));
  base.rotation.x = -Math.PI / 2;
  base.receiveShadow = true;
  g.add(base);
  for (const r of ROOMS) {
    const f = new THREE.Mesh(new THREE.PlaneGeometry(r.x1 - r.x0, r.z1 - r.z0), mat(r.floor, { rough: 0.95 }));
    f.rotation.x = -Math.PI / 2;
    f.position.set((r.x0 + r.x1) / 2, 0.01, (r.z0 + r.z1) / 2);
    f.receiveShadow = true;
    g.add(f);
    // vạch màu phòng ban dọc tường hành lang
    const zEdge = r.z1 <= 0 ? r.z1 - 0.25 : r.z0 + 0.25;
    g.add(box(r.x1 - r.x0 - 0.4, 0.02, 0.18, mat(r.accent), (r.x0 + r.x1) / 2, 0.02, zEdge, false));
    const signZ = r.z1 <= 0 ? r.z0 + 0.5 : r.z0 + 0.5;
    g.add(signLabel(r.label, "o3-room", (r.x0 + r.x1) / 2, r.z1 <= 0 ? 2.9 : 1.9, signZ));
    const d = doorIn(r);
    const mark = new THREE.Mesh(new THREE.PlaneGeometry(DOOR_W - 0.4, 1.2), mat("#FFFFFF", { rough: 0.9 }));
    mark.rotation.x = -Math.PI / 2;
    mark.position.set(d.x, 0.015, r.z1 <= 0 ? r.z1 - 0.6 : r.z0 + 0.6);
    g.add(mark);
  }
  // hành lang: thảm chạy dài
  const runner = new THREE.Mesh(new THREE.PlaneGeometry(SPAN.x1 - SPAN.x0 - 2, 1.6), mat("#BFC8C0", { rough: 1 }));
  runner.rotation.x = -Math.PI / 2;
  runner.position.set(0, 0.012, 0);
  runner.receiveShadow = true;
  g.add(runner);

  const wall = mat("#FBFBF8");
  const wallLow = mat("#EEF0EC");
  // tường ngoài: phía sau cao, phía trước thấp để nhìn vào
  wallX(g, SPAN.x0, SPAN.x1, BACK.z0 - T / 2, 2.6, wall);
  wallX(g, SPAN.x0, SPAN.x1, FRONT.z1 + T / 2, 0.45, wallLow);
  wallZ(g, BACK.z0, FRONT.z1, SPAN.x0 - T / 2, 2.6, wall);
  wallZ(g, BACK.z0, FRONT.z1, SPAN.x1 + T / 2, 2.6, wall);
  // cửa sổ trên tường sau
  for (let x = -20; x <= 20; x += 8) g.add(box(4.5, 1.1, 0.05, mat("#BFE0F2", { rough: 0.2, emissive: "#203845" }), x, 1.75, BACK.z0 + 0.02, false));
  // vách giữa các phòng
  for (const x of [-14, 4, 16]) wallZ(g, BACK.z0, BACK.z1, x, WALL_H, wall);
  for (const x of [-12, 4]) wallZ(g, FRONT.z0, FRONT.z1, x, WALL_H, wall);
  // tường giáp hành lang có cửa
  const back = ROOMS.filter((r) => r.z1 <= 0);
  const front = ROOMS.filter((r) => r.z0 >= 0 && r.key !== "meeting");
  wallX(g, SPAN.x0, SPAN.x1, BACK.z1, WALL_H, wall, back.map((r) => r.doorX));
  for (const r of front) wallX(g, r.x0, r.x1, FRONT.z0, WALL_H, wall, [r.doorX]);
  // phòng họp: vách kính
  const meet = ROOMS.find((r) => r.key === "meeting")!;
  const glass = new THREE.MeshStandardMaterial({ color: "#A9D3E8", transparent: true, opacity: 0.28, roughness: 0.1 });
  wallX(g, meet.x0, meet.x1, FRONT.z0, 2.1, glass, [meet.doorX]);
  for (const x of [meet.x0 + 0.1, meet.x1 - 0.1]) g.add(box(0.12, 2.1, 0.12, mat("#9AA3AD"), x, 1.05, FRONT.z0));

  // phòng họp: bàn dài + màn hình
  const t = MEETING_TABLE;
  g.add(box(t.len, 0.1, t.wid, mat("#8A5A3B", { rough: 0.5 }), t.x, 0.76, t.z));
  for (const dx of [-t.len / 2 + 0.6, t.len / 2 - 0.6]) g.add(box(0.2, 0.72, t.wid - 0.6, mat("#5E3D28"), t.x + dx, 0.36, t.z));
  for (let i = 0; i < 7; i++) {
    const x = t.x - 4.5 + i * 1.5;
    g.add(chair(x, t.z - t.wid / 2 - 0.55, 0, "#3E4C59"));
    g.add(chair(x, t.z + t.wid / 2 + 0.55, Math.PI, "#3E4C59"));
  }
  g.add(chair(t.x - t.len / 2 - 0.9, t.z, Math.PI / 2, "#23704D"));
  g.add(chair(t.x + t.len / 2 + 0.9, t.z, -Math.PI / 2, "#3E4C59"));
  // màn hình lớn đặt sát vách kính phía hành lang, quay về phía người xem
  g.add(box(4.2, 1.6, 0.12, mat("#111820", { rough: 0.3 }), t.x - 4.3, 1.55, FRONT.z0 + 0.45));
  g.add(box(0.15, 0.75, 0.15, mat("#6B7280"), t.x - 4.3, 0.37, FRONT.z0 + 0.45));
  const tvEl = document.createElement("div");
  tvEl.className = "o3-tv";
  const tv = new CSS2DObject(tvEl);
  tv.position.set(t.x - 4.3, 1.55, FRONT.z0 + 0.6);
  g.add(tv);
  plant(g, meet.x0 + 0.8, FRONT.z1 - 0.8);
  plant(g, meet.x1 - 0.8, FRONT.z1 - 0.8);

  // góc cà phê: quầy, máy pha, bàn cao, sofa, thảm
  const c = COUNTER;
  g.add(box(c.len, 1.0, 0.8, mat("#7A4E2D", { rough: 0.6 }), c.x, 0.5, c.z));
  g.add(box(c.len + 0.1, 0.06, 0.9, mat("#E8E2D6", { rough: 0.3 }), c.x, 1.03, c.z));
  g.add(box(0.7, 0.75, 0.55, mat("#2D2D30", { rough: 0.3 }), c.x - 2.5, 1.43, c.z));
  g.add(box(0.35, 0.18, 0.06, mat("#9EE6B5", { emissive: "#2F7A4A" }), c.x - 2.5, 1.6, c.z - 0.3, false));
  for (let i = 0; i < 4; i++) g.add(cyl(0.08, 0.07, 0.16, mat("#FFFFFF", { rough: 0.3 }), c.x - 0.6 + i * 0.3, 1.14, c.z - 0.1, 10));
  g.add(cyl(0.3, 0.3, 0.5, mat("#C24D2C"), c.x + 2.8, 1.31, c.z)); // hũ bánh
  for (const p of PANTRY_TABLES) {
    g.add(cyl(0.7, 0.7, 0.06, mat("#F1E6D2", { rough: 0.4 }), p.x, 1.05, p.z, 24));
    g.add(cyl(0.06, 0.06, 1.0, mat("#7A7F86"), p.x, 0.5, p.z, 8));
    g.add(cyl(0.35, 0.35, 0.04, mat("#7A7F86"), p.x, 0.02, p.z, 16));
  }
  const rug = new THREE.Mesh(new THREE.CircleGeometry(3.2, 40), mat("#E2C9A6", { rough: 1 }));
  rug.rotation.x = -Math.PI / 2;
  rug.position.set(12.5, 0.02, 8);
  rug.scale.set(1.7, 1, 1.15);
  rug.receiveShadow = true;
  g.add(rug);
  g.add(box(1.0, 0.45, 4.4, mat("#4C7A6B"), SOFA.x + 0.2, 0.32, SOFA.z));
  g.add(box(0.35, 0.9, 4.4, mat("#3F6A5C"), SOFA.x + 0.75, 0.55, SOFA.z));
  plant(g, 23, 3.2, 1.2);
  plant(g, 5.2, 12.8);

  // trang trí phòng ban
  plant(g, -23, -13, 1.2); // điều hành
  g.add(box(2.6, 2.0, 0.5, mat("#8B6A4E"), -21, 1.0, -13.5)); // tủ sách
  for (let i = 0; i < 6; i++) g.add(box(0.15, 0.4, 0.3, mat(["#C0392B", "#2F6AA3", "#E0A030"][i % 3]), -22 + i * 0.35, 1.35, -13.4));
  g.add(box(3.4, 1.4, 0.08, mat("#FFFFFF", { rough: 0.4 }), -5, 1.6, -13.85)); // bảng trắng marketing
  plant(g, 3.2, -13, 1.1);
  plant(g, 15.2, -13);
  plant(g, 23.2, -13);
  g.add(box(1.0, 2.0, 0.8, mat("#262B33", { rough: 0.4 }), -23.2, 1.0, 13.2)); // tủ máy chủ phòng công nghệ
  for (let i = 0; i < 5; i++) g.add(box(0.06, 0.06, 0.02, mat("#6CCB98", { emissive: "#2F7A4A" }), -23.2 + 0.3, 0.5 + i * 0.3, 12.79, false));
  plant(g, -12.8, 13);
  return { group: g, tv: tvEl };
}

export type DeskMesh = { group: THREE.Group; screen: THREE.MeshStandardMaterial; sign: CSS2DObject };

/** Một bàn làm việc: mặt bàn, chân, màn hình (sáng theo trạng thái thật của agent), ghế, biển tên khi vắng. */
export function buildDesk(d: Desk): DeskMesh {
  const g = new THREE.Group();
  g.position.set(d.pos.x, 0, d.pos.z);
  const w = d.big ? 2.2 : 1.8;
  g.add(box(w, 0.08, 0.95, mat(d.big ? "#7A5236" : "#C8B79E", { rough: 0.55 }), 0, 0.74, 0));
  for (const x of [-w / 2 + 0.1, w / 2 - 0.1]) g.add(box(0.08, 0.72, 0.85, mat("#7A7F86"), x, 0.36, 0));
  // màn hình quay về người ngồi (phía -z); mặt sau có dải đèn nhìn được từ phía người xem: sáng theo trạng thái thật
  g.add(box(0.12, 0.3, 0.12, mat("#30363D"), 0, 0.93, 0.25));
  g.add(box(0.95, 0.58, 0.06, mat("#30363D", { rough: 0.3 }), 0, 1.33, 0.28));
  const screen = new THREE.MeshStandardMaterial({ color: "#1A2128", emissive: "#000000", roughness: 0.3 });
  const s = new THREE.Mesh(new THREE.PlaneGeometry(0.85, 0.48), screen);
  s.rotation.y = Math.PI;
  s.position.set(0, 1.33, 0.245);
  g.add(s);
  const bar = new THREE.Mesh(new THREE.BoxGeometry(0.7, 0.07, 0.02), screen);
  bar.position.set(0, 1.12, 0.32);
  g.add(bar);
  g.add(box(0.6, 0.03, 0.2, mat("#E6E8EA"), 0, 0.795, -0.12)); // bàn phím
  g.add(cyl(0.06, 0.05, 0.12, mat("#FFFFFF", { rough: 0.3 }), w / 2 - 0.3, 0.84, -0.1, 10)); // cốc
  g.add(chair(0, -1.0, 0, d.big ? "#23704D" : "#2F3A44"));
  const el = document.createElement("div");
  el.className = "o3-away";
  const sign = new CSS2DObject(el);
  sign.visible = false;
  sign.position.set(0, 1.15, -0.6);
  g.add(sign);
  return { group: g, screen, sign };
}
