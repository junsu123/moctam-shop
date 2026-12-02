"""Thang bằng chứng L0–L3 (BRAIN_SPEC §7.3, SRS §5.4): tính thuần, không đụng CSDL, tất định (RNG gieo theo dữ liệu).

- L0 quan sát: chưa đủ điều kiện nào bên dưới (chỉ nằm trong episodic).
- L1 gợi ý: nhóm có ≥ 3 trải nghiệm, ≥ 3 mẫu và ≥ 75 % mẫu cùng chiều so với phần còn lại, chênh ≥ 0,1 điểm, kiểm định
  hoán vị p ≤ 0,1 (chưa hiệu chỉnh: gợi ý được phép yếu, nhưng không phải nhiễu thuần). Mỗi (agent, loại việc) giữ tối
  đa 2 gợi ý mạnh nhất, để ngữ cảnh của agent không đầy gợi ý.
- L2 tương quan: ≥ 10 mẫu (mỗi nhóm ≥ 4), chênh ≥ 0,1 điểm và vượt nhiễu: khoảng tin cậy bootstrap của chênh lệch
  không chứa 0, HOẶC hậu nghiệm Beta P(tốt hơn) đủ cao (như BRAIN_SPEC), VÀ kiểm định hoán vị có p ≤ α/k. Mức ý nghĩa
  chia cho số phép so sánh đã thử (Bonferroni), vì mỗi (agent, loại việc) thử nhiều đặc trưng.
  Vì sao thêm kiểm định hoán vị: mô phỏng 300 bộ dữ liệu nhiễu cho thấy chỉ dùng bootstrap percentile + Beta thì 20–30 %
  bộ nhiễu "ra" bài học L2 (nhóm 4–7 mẫu làm khoảng bootstrap hẹp giả tạo). Kiểm định hoán vị chính xác dưới giả thuyết
  "không có khác biệt", nên tỉ lệ báo nhầm bị chặn đúng ở α (xem tests/test_evidence.py).
- L3 đã kiểm chứng: chỉ từ thí nghiệm đối chứng đăng ký trước (Growth Director, Sprint 7); mô-đun này không tự sinh L3.

Bài học L2 không được viết dạng nhân quả: `causal_phrases` là kiểm tra tất định trên văn bản bài học.
"""

from __future__ import annotations

import hashlib
import random
import re
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

VERSION = "1.0.0"
L1_MIN = 3
L1_SAME_DIRECTION = 0.75
L1_P = 0.10
L1_KEEP = 2
L2_MIN = 10
L2_MIN_GROUP = 4
MIN_EFFECT = 0.10  # điểm đánh giá 0–1: chênh dưới 0,1 không đáng thành bài học dù có ý nghĩa thống kê
ALPHA = 0.05  # khoảng tin cậy bootstrap 95 % trước hiệu chỉnh
P_BETTER = 0.90  # ngưỡng hậu nghiệm Beta trước hiệu chỉnh: P(tốt hơn) ≥ 1 − 0,1/k
SUCCESS = 0.70  # điểm ≥ 0,7 coi là "đạt" cho mô hình Beta
BOOTSTRAP = 2000
PERMUTATIONS = 2000
DRAWS = 4000
REVIEW_DAYS = 60  # bài học L2 có hạn xem lại

# Tết Nguyên đán (dương lịch): cửa sổ gây nhiễu −21 … +7 ngày
TET = [date(2026, 2, 17), date(2027, 2, 6), date(2028, 1, 26), date(2029, 2, 13), date(2030, 2, 3)]
UNCHECKED = "chưa có dữ liệu để loại trừ: Flash Sale, ngân sách quảng cáo, sản phẩm hết hàng"

CAUSAL = re.compile(
    r"(?<!\w)(vì|bởi vì|nên|do đó|dẫn đến|dẫn tới|khiến|làm cho|giúp|gây ra|nhờ|là nguyên nhân|kéo theo)(?!\w)", re.IGNORECASE
)


@dataclass(frozen=True)
class Sample:
    id: str
    score: float
    at: datetime
    features: dict[str, str | None]


@dataclass
class Finding:
    feature: str
    value: str
    level: str  # L0 | L1 | L2
    n_a: int
    n_b: int
    mean_a: float
    mean_b: float
    diff: float
    ci: tuple[float, float] | None
    p_better: float | None
    p_perm: float
    k: int
    ids: list[str] = field(default_factory=list)
    confounders: list[str] = field(default_factory=list)

    @property
    def n(self) -> int:
        return self.n_a + self.n_b


def seed_of(*parts: object) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16], 16)


def bootstrap_ci(a: list[float], b: list[float], alpha: float, rng: random.Random, n: int = BOOTSTRAP) -> tuple[float, float]:
    """Khoảng tin cậy percentile của mean(a) − mean(b), lấy mẫu lại có hoàn lại từng nhóm."""
    diffs = sorted(statistics.fmean(rng.choices(a, k=len(a))) - statistics.fmean(rng.choices(b, k=len(b))) for _ in range(n))
    lo = diffs[max(0, int(alpha / 2 * n))]
    hi = diffs[min(n - 1, int((1 - alpha / 2) * n) - 1)]
    return lo, hi


def permutation_p(a: list[float], b: list[float], rng: random.Random, n: int = PERMUTATIONS) -> float:
    """p hai phía của |mean(a) − mean(b)| khi tráo nhãn nhóm ngẫu nhiên (cộng 1 ở tử và mẫu để không bao giờ bằng 0)."""
    obs = abs(statistics.fmean(a) - statistics.fmean(b)) - 1e-12
    pool, na = [*a, *b], len(a)
    hits = 0
    for _ in range(n):
        rng.shuffle(pool)
        if abs(statistics.fmean(pool[:na]) - statistics.fmean(pool[na:])) >= obs:
            hits += 1
    return (hits + 1) / (n + 1)


def p_better(a: list[float], b: list[float], rng: random.Random, draws: int = DRAWS) -> float:
    """P(tỉ lệ đạt của a > của b) với hậu nghiệm Beta(1 + đạt, 1 + không đạt); "đạt" = điểm ≥ SUCCESS."""
    sa, sb = sum(x >= SUCCESS for x in a), sum(x >= SUCCESS for x in b)
    fa, fb = len(a) - sa, len(b) - sb
    wins = sum(rng.betavariate(1 + sa, 1 + fa) > rng.betavariate(1 + sb, 1 + fb) for _ in range(draws))
    return wins / draws


def beta_summary(s: float, f: float, seed: int = 0) -> dict[str, float]:
    """Độ tin cậy Beta(1 + s, 1 + f): kỳ vọng + khoảng 90 % (lấy mẫu gieo cố định, tất định)."""
    a, b = 1 + s, 1 + f
    rng = random.Random(seed)  # noqa: S311 — thống kê tất định, không phải mật mã
    xs = sorted(rng.betavariate(a, b) for _ in range(DRAWS))
    return {"mean": round(a / (a + b), 3), "lo": round(xs[int(0.05 * DRAWS)], 3), "hi": round(xs[int(0.95 * DRAWS) - 1], 3)}


def _tet_hits(days: list[date]) -> list[int]:
    return sorted({t.year for t in TET for d in days if t - timedelta(days=21) <= d <= t + timedelta(days=7)})


def confounders(a: list[Sample], b: list[Sample]) -> list[str]:
    out = []
    ma = statistics.median(s.at.timestamp() for s in a)
    mb = statistics.median(s.at.timestamp() for s in b)
    if abs(ma - mb) > 21 * 86400:
        da, db = (datetime.fromtimestamp(x).strftime("%d/%m/%Y") for x in (ma, mb))
        out.append(f"hai nhóm rơi vào thời gian khác nhau (giữa nhóm: {da} so với {db})")
    years = _tet_hits([s.at.date() for s in [*a, *b]])
    if years:
        out.append("có mẫu trong dịp Tết " + ", ".join(map(str, years)))
    out.append(UNCHECKED)
    return out


def analyze(samples: list[Sample], scope_key: str = "") -> list[Finding]:
    """Thử từng (đặc trưng = giá trị) so với phần còn lại. Trả mọi phép thử (kể cả L0) để lưu thống kê và nghỉ hưu bài cũ."""
    tests: list[tuple[str, str, list[Sample], list[Sample]]] = []
    names = sorted({k for s in samples for k in s.features})
    for f in names:
        known = [s for s in samples if s.features.get(f) is not None]
        values = sorted({str(s.features[f]) for s in known})
        if len(values) < 2:
            continue
        for v in values:
            a = [s for s in known if s.features[f] == v]
            b = [s for s in known if s.features[f] != v]
            if len(a) >= L1_MIN and len(b) >= L1_MIN:
                tests.append((f, v, a, b))
            if len(values) == 2:  # nhị phân: thử một chiều là đủ (chiều kia là đối xứng)
                break
    k = max(1, len(tests))
    out: list[Finding] = []
    for f, v, a, b in tests:
        xa, xb = [s.score for s in a], [s.score for s in b]
        ma, mb = statistics.fmean(xa), statistics.fmean(xb)
        diff = ma - mb
        seed = seed_of(VERSION, scope_key, f, v, *sorted((s.id, s.score) for s in [*a, *b]))
        rng = random.Random(seed)  # noqa: S311 — thống kê tất định, không phải mật mã
        sign = 1 if diff >= 0 else -1
        same = sum(1 for x in xa if sign * (x - mb) > 0)
        pp = permutation_p(xa, xb, rng)
        level = "L0"
        if abs(diff) >= MIN_EFFECT and same >= L1_MIN and same / len(xa) >= L1_SAME_DIRECTION and pp <= L1_P:
            level = "L1"
        ci = pb = None
        if len(xa) + len(xb) >= L2_MIN and min(len(xa), len(xb)) >= L2_MIN_GROUP:
            ci = bootstrap_ci(xa, xb, ALPHA / k, rng)
            pb = p_better(xa, xb, rng)
            pb_dir = pb if diff >= 0 else 1 - pb  # xác suất theo đúng chiều của chênh lệch
            ci_excludes_0 = ci[0] > 0 if diff > 0 else ci[1] < 0
            if abs(diff) >= MIN_EFFECT and (ci_excludes_0 or pb_dir >= 1 - (1 - P_BETTER) / k) and pp <= ALPHA / k:
                level = "L2"
        out.append(
            Finding(
                feature=f, value=v, level=level, n_a=len(xa), n_b=len(xb), mean_a=round(ma, 3), mean_b=round(mb, 3),
                diff=round(diff, 3), ci=(round(ci[0], 3), round(ci[1], 3)) if ci else None,
                p_better=round(pb, 3) if pb is not None else None, p_perm=round(pp, 4), k=k, ids=[s.id for s in [*a, *b]],
                confounders=confounders(a, b) if level != "L0" else [],
            )
        )  # fmt: skip
    hints = sorted((h for h in out if h.level == "L1"), key=lambda h: (h.p_perm, -abs(h.diff)))
    for h in hints[L1_KEEP:]:  # quá số gợi ý giữ lại: hạ về L0
        h.level, h.confounders = "L0", []
    return out


def causal_phrases(text: str) -> list[str]:
    """Từ ngữ nhân quả trong bài học (L1/L2 phải viết dạng tương quan)."""
    return sorted({m.group(1).lower() for m in CAUSAL.finditer(text)})


def _n(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")


def lesson_text(f: Finding, task_type: str, label: str, review_at: date | None) -> tuple[str, str]:
    """(tiêu đề, nội dung) của bài học. Không dùng LLM: số liệu là của hệ thống, câu chữ cố định, không có từ nhân quả."""
    hl = "cao hơn" if f.diff > 0 else "thấp hơn"
    if f.level == "L2":
        head = f"Tương quan (L2, {f.n} mẫu"
        head += f", xem lại trước {review_at:%d/%m/%Y})" if review_at else ")"
    else:
        head = f"Gợi ý, chưa kiểm chứng (L1, {f.n} mẫu)"
    body = (
        f"{head}: với việc «{task_type}», {label} có điểm đánh giá trung bình {_n(f.mean_a)}, {hl} các việc còn lại "
        f"({_n(f.mean_b)}; {f.n_a}/{f.n_b} mẫu"
        + (f"; khoảng tin cậy của chênh lệch {_n(f.ci[0])} đến {_n(f.ci[1])}" if f.ci and f.level == "L2" else "")
        + "). Đây là tương quan, chưa phải nhân quả."
    )
    if f.confounders:
        body += " Lưu ý: " + "; ".join(f.confounders) + "."
    title = f"{'Bài học' if f.level == 'L2' else 'Gợi ý'} «{task_type}»: {label} → điểm {hl}"
    return title[:200], body
