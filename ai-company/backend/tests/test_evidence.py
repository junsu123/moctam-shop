"""LT-06: thang bằng chứng (tính thuần, không cần CSDL). Dữ liệu sinh bằng RNG gieo cố định: chạy lại cho cùng kết quả."""

import random
from datetime import UTC, date, datetime, timedelta

from app.learning import evidence as ev

T0 = datetime(2026, 9, 1, tzinfo=UTC)


def _ds(seed: int, n: int, effect: float = 0.0, start: datetime = T0) -> list[ev.Sample]:
    """n việc, 4 đặc trưng ngẫu nhiên độc lập với điểm; `effect` > 0 thì việc có gắn sản phẩm được cộng điểm thật."""
    r = random.Random(seed)
    out = []
    for i in range(n):
        f: dict[str, str | None] = {
            "length": r.choice(["ngan", "vua", "dai"]),
            "product": r.choice(["co", "khong"]),
            "kind": r.choice(["faq", "blog"]),
            "daypart": r.choice(["sang", "chieu", "toi"]),
        }
        score = r.betavariate(5, 3)
        if effect and f["product"] == "co":
            score = min(1.0, score + effect)
        out.append(ev.Sample(f"x{seed}-{i}", round(score, 3), start + timedelta(days=r.randint(0, 60)), f))
    return out


def test_lt06_two_samples_no_lesson() -> None:
    fs = ev.analyze(_ds(1, 2))
    assert all(f.level == "L0" for f in fs)
    # 2 mẫu hiệu ứng cực lớn vẫn không thành bài học
    big = [ev.Sample("a", 1.0, T0, {"p": "co"}), ev.Sample("b", 0.0, T0, {"p": "khong"})]
    assert ev.analyze(big) == []


def test_lt06_ten_noise_samples_do_not_reach_l2() -> None:
    """10 mẫu nhiễu: không vượt L2. Kiểm cả tính chất thống kê: tỉ lệ bộ nhiễu "ra" L2 bị chặn ở α = 5 % (Bonferroni trên
    kiểm định hoán vị). Ước lượng từ 150 bộ dao động ±1,8 %, nên so với cận trên 97,5 % của Binomial(150; 0,05) = 13 bộ.
    Trước khi thêm kiểm định hoán vị, con số này là 20–30 % (45 bộ trở lên)."""
    assert not any(f.level == "L2" for f in ev.analyze(_ds(7, 10), "noise"))
    hits = sum(any(f.level == "L2" for f in ev.analyze(_ds(100 + s, 10 + s % 11), f"n{s}")) for s in range(150))
    assert hits <= 13, hits
    # gợi ý L1 trên nhiễu: tối đa 2 mỗi bộ, luôn có nhãn "chưa kiểm chứng" khi thành văn bản
    for s in range(30):
        assert sum(f.level == "L1" for f in ev.analyze(_ds(500 + s, 20), f"h{s}")) <= ev.L1_KEEP


def test_lt06_real_effect_reaches_l2_labelled_correlation() -> None:
    fs = ev.analyze(_ds(42, 40, effect=0.35), "agent:content_agent|blog")
    l2 = [f for f in fs if f.level == "L2"]
    assert [(f.feature, f.value) for f in l2] == [("product", "co")]
    f = l2[0]
    assert f.n == 40 and f.diff >= 0.15 and f.ci and f.ci[0] > 0 and f.p_perm <= ev.ALPHA / f.k
    assert f.k == 8  # length 3 + daypart 3 + kind 1 + product 1 phép so sánh → Bonferroni chia 8
    title, body = ev.lesson_text(f, "blog", "bài có gắn sản phẩm", date(2026, 12, 1))
    assert body.startswith("Tương quan (L2, 40 mẫu, xem lại trước 01/12/2026)")
    assert "Đây là tương quan, chưa phải nhân quả." in body and "cao hơn" in body
    assert ev.causal_phrases(title + " " + body) == []
    assert ev.UNCHECKED in body  # gây nhiễu chưa loại trừ được ghi rõ
    # tất định: chạy lại cho đúng kết quả
    again = [g for g in ev.analyze(_ds(42, 40, effect=0.35), "agent:content_agent|blog") if g.level == "L2"][0]
    assert (again.ci, again.p_better, again.p_perm) == (f.ci, f.p_better, f.p_perm)


def test_causal_wording_and_confounders() -> None:
    assert ev.causal_phrases("Bài ngắn nên được duyệt nhiều hơn vì người đọc thích") == ["nên", "vì"]
    assert ev.causal_phrases("Bài có gắn sản phẩm khiến điểm tăng; giúp SEO") == ["giúp", "khiến"]
    assert ev.causal_phrases("Đây là tương quan, chưa phải nhân quả.") == []
    # mẫu rơi vào dịp Tết 2027 + hai nhóm lệch thời gian → ghi gây nhiễu
    a = [ev.Sample(f"a{i}", 0.9, datetime(2027, 1, 25, tzinfo=UTC), {"x": "1"}) for i in range(3)]
    b = [ev.Sample(f"b{i}", 0.4, datetime(2026, 10, 1, tzinfo=UTC), {"x": "0"}) for i in range(3)]
    cf = ev.confounders(a, b)
    assert any("thời gian khác nhau" in c for c in cf) and "có mẫu trong dịp Tết 2027" in cf and ev.UNCHECKED in cf


def test_beta_summary() -> None:
    s = ev.beta_summary(8, 2)
    assert s["mean"] == 0.75 and s["lo"] < 0.75 < s["hi"]
    assert ev.beta_summary(0, 0) == ev.beta_summary(0, 0)  # tất định
    assert ev.beta_summary(0, 0)["mean"] == 0.5
