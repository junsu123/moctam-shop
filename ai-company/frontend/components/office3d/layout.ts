// Mặt bằng văn phòng 3D: phòng ban, bàn làm việc, phòng họp, góc cà phê, hành lang và đường đi.
// Đơn vị: mét. Trục x sang phải, z hướng về phía người xem; hành lang chạy dọc z = 0.
// Không phụ thuộc three.js để dễ đọc và dễ sửa bố cục.

export type Vec = { x: number; z: number };
export type RoomKind = "dept" | "meeting" | "pantry";
export type Room = {
  key: string;
  label: string;
  kind: RoomKind;
  x0: number;
  x1: number;
  z0: number;
  z1: number;
  /** Cửa nằm trên tường giáp hành lang, tại x này. */
  doorX: number;
  floor: string;
  accent: string;
};
/** Một chỗ đứng/ngồi: vị trí, hướng nhìn (rad, quanh trục y), tư thế, và các điểm đi từ cửa phòng vào tới chỗ. */
export type Spot = { room: string; pos: Vec; face: number; pose: "sit" | "stand"; approach: Vec[] };

export const BACK = { z0: -14, z1: -2 }; // dãy phòng phía sau hành lang
export const FRONT = { z0: 2, z1: 14 }; // dãy phòng phía trước
export const SPAN = { x0: -24, x1: 24 };

export const DEPT_COLOR: Record<string, string> = {
  executive: "#1F6F4A",
  marketing: "#E07A3F",
  sales: "#2F6AA3",
  growth: "#8E5BB5",
  technology: "#2A9D8F",
};

export const ROOMS: Room[] = [
  { key: "executive", label: "Điều hành", kind: "dept", x0: -24, x1: -14, ...BACK, doorX: -16.5, floor: "#E6EFE9", accent: DEPT_COLOR.executive },
  { key: "marketing", label: "Marketing", kind: "dept", x0: -14, x1: 4, ...BACK, doorX: -2.5, floor: "#F7EBE2", accent: DEPT_COLOR.marketing },
  { key: "sales", label: "Kinh doanh", kind: "dept", x0: 4, x1: 16, ...BACK, doorX: 10, floor: "#E5EDF6", accent: DEPT_COLOR.sales },
  { key: "growth", label: "Tăng trưởng", kind: "dept", x0: 16, x1: 24, ...BACK, doorX: 18, floor: "#EFE8F5", accent: DEPT_COLOR.growth },
  { key: "technology", label: "Công nghệ & Dữ liệu", kind: "dept", x0: -24, x1: -12, ...FRONT, doorX: -18, floor: "#E2F1EF", accent: DEPT_COLOR.technology },
  { key: "meeting", label: "Phòng họp", kind: "meeting", x0: -12, x1: 4, ...FRONT, doorX: -4, floor: "#ECEEF0", accent: "#4B5563" },
  { key: "pantry", label: "Góc cà phê", kind: "pantry", x0: 4, x1: 24, ...FRONT, doorX: 8, floor: "#F3EADF", accent: "#8B5E3C" },
];
export const roomByKey = Object.fromEntries(ROOMS.map((r) => [r.key, r])) as Record<string, Room>;

const isBack = (r: Room) => r.z1 <= 0;
/** Điểm ngay trong cửa phòng. */
export const doorIn = (r: Room): Vec => ({ x: r.doorX, z: isBack(r) ? r.z1 - 1 : r.z0 + 1 });
/** Điểm trên hành lang trước cửa phòng. */
export const doorOut = (r: Room): Vec => ({ x: r.doorX, z: 0 });

// ---------------------------------------------------------------- bàn làm việc
export type Desk = { room: string; pos: Vec; big: boolean };
const DESKS: Record<string, Vec[]> = {
  executive: [{ x: -19, z: -9 }],
  marketing: [
    { x: -10, z: -11 },
    { x: -5, z: -11 },
    { x: 0, z: -11 },
    { x: -10, z: -6 },
    { x: -5, z: -6 },
    { x: 0, z: -6 },
  ],
  sales: [
    { x: 7.5, z: -11 },
    { x: 12.5, z: -11 },
    { x: 7.5, z: -6 },
    { x: 12.5, z: -6 },
  ],
  growth: [{ x: 20, z: -9 }],
  technology: [
    { x: -21, z: 5.5 },
    { x: -15, z: 5.5 },
    { x: -18, z: 10 },
  ],
};
export const CHAIR_DZ = 1.0; // ghế ở phía sau bàn (phía -z), người ngồi quay mặt về phía người xem (+z)
const LANE_DZ = 1.9; // lối đi sau dãy ghế

function deskSpot(room: Room, d: Vec): Spot {
  const lane = d.z - LANE_DZ;
  return {
    room: room.key,
    pos: { x: d.x, z: d.z - CHAIR_DZ },
    face: 0,
    pose: "sit",
    approach: [doorIn(room), { x: room.doorX, z: lane }, { x: d.x, z: lane }],
  };
}

/** Gán bàn cho agent theo phòng ban, theo thứ tự `agents` (giám đốc đứng trước trong sort_order). */
export function assignDesks(agents: { agent_key: string; department: string; kind: string }[]): Map<string, { desk: Desk; spot: Spot }> {
  const out = new Map<string, { desk: Desk; spot: Spot }>();
  const used: Record<string, number> = {};
  const overflow: string[] = [];
  for (const a of agents) {
    const list = DESKS[a.department];
    const i = used[a.department] ?? 0;
    if (!list || i >= list.length) {
      overflow.push(a.agent_key);
      continue;
    }
    used[a.department] = i + 1;
    const room = roomByKey[a.department];
    out.set(a.agent_key, { desk: { room: room.key, pos: list[i], big: a.kind !== "specialist" }, spot: deskSpot(room, list[i]) });
  }
  // Phòng ban mới chưa có trong mặt bằng: ngồi tạm ở dãy bàn phụ trong phòng Công nghệ (vẫn thấy được, không mất người)
  const tech = roomByKey.technology;
  overflow.forEach((key, i) => {
    const pos = { x: -22 + (i % 4) * 2.6, z: 13.2 };
    out.set(key, { desk: { room: tech.key, pos, big: false }, spot: deskSpot(tech, pos) });
  });
  return out;
}

// ---------------------------------------------------------------- phòng họp
export const MEETING_TABLE = { x: -4, z: 8.5, len: 11, wid: 2.4 };
/** 16 ghế: đầu bàn (chủ trì) trước, rồi xen kẽ hai bên. */
export function meetingSeats(): Spot[] {
  const r = roomByKey.meeting;
  const t = MEETING_TABLE;
  const seats: Spot[] = [];
  const entry = [doorIn(r), { x: r.doorX, z: t.z - t.wid / 2 - 1.4 }];
  seats.push({ room: r.key, pos: { x: t.x - t.len / 2 - 0.9, z: t.z }, face: Math.PI / 2, pose: "sit", approach: [...entry, { x: t.x - t.len / 2 - 0.9, z: t.z - 2.4 }] });
  for (let i = 0; i < 7; i++) {
    const x = t.x - 4.5 + i * 1.5;
    seats.push({ room: r.key, pos: { x, z: t.z - t.wid / 2 - 0.55 }, face: 0, pose: "sit", approach: [...entry, { x, z: t.z - t.wid / 2 - 1.4 }] });
    seats.push({
      room: r.key,
      pos: { x, z: t.z + t.wid / 2 + 0.55 },
      face: Math.PI,
      pose: "sit",
      approach: [...entry, { x: t.x + t.len / 2 + 1.2, z: t.z - t.wid / 2 - 1.4 }, { x: t.x + t.len / 2 + 1.2, z: t.z + t.wid / 2 + 1.4 }, { x, z: t.z + t.wid / 2 + 1.4 }],
    });
  }
  seats.push({ room: r.key, pos: { x: t.x + t.len / 2 + 0.9, z: t.z }, face: -Math.PI / 2, pose: "sit", approach: [...entry, { x: t.x + t.len / 2 + 0.9, z: t.z - 2.4 }] });
  return seats;
}

// ---------------------------------------------------------------- góc cà phê
export const PANTRY_TABLES: Vec[] = [
  { x: 9.5, z: 6.3 },
  { x: 15.5, z: 6.3 },
  { x: 12.5, z: 10.2 },
];
export const SOFA = { x: 21.6, z: 9.5 };
export const COUNTER = { x: 13, z: 13, len: 9 };
/** Chỗ đứng quanh 3 bàn cao (mỗi bàn 4 người) + 3 chỗ trên sofa. Người rảnh lấp bàn thứ nhất trước để thành nhóm trò chuyện. */
export function pantrySpots(): Spot[] {
  const r = roomByKey.pantry;
  const entry = [doorIn(r)];
  const out: Spot[] = [];
  for (const t of PANTRY_TABLES) {
    for (let i = 0; i < 4; i++) {
      const a = (i / 4) * Math.PI * 2 + Math.PI / 4;
      const pos = { x: t.x + Math.cos(a) * 1.45, z: t.z + Math.sin(a) * 1.45 };
      out.push({ room: r.key, pos, face: Math.atan2(t.x - pos.x, t.z - pos.z), pose: "stand", approach: entry });
    }
  }
  for (let i = 0; i < 3; i++) {
    const pos = { x: SOFA.x, z: SOFA.z - 1.3 + i * 1.3 };
    out.push({ room: r.key, pos, face: -Math.PI / 2, pose: "sit", approach: [...entry, { x: SOFA.x - 1.6, z: pos.z }] });
  }
  return out;
}

/** Chỗ đứng cạnh một chỗ khác (đến bàn đồng nghiệp trao đổi việc). */
export function besideSpot(s: Spot): Spot {
  const pos = { x: s.pos.x + 1.15, z: s.pos.z + 0.35 };
  return { room: s.room, pos, face: Math.atan2(s.pos.x - pos.x, s.pos.z - pos.z), pose: "stand", approach: s.approach };
}

// ---------------------------------------------------------------- đường đi
/** Các điểm phải đi qua từ chỗ `a` sang chỗ `b` (không gồm điểm đầu). Khác phòng thì ra cửa, theo hành lang, vào cửa phòng kia. */
export function route(a: Spot, b: Spot): Vec[] {
  const out = [...a.approach].reverse();
  if (a.room !== b.room) {
    out.push(doorOut(roomByKey[a.room]), doorOut(roomByKey[b.room]));
  }
  out.push(...b.approach, b.pos);
  return out;
}
