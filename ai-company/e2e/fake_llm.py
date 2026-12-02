"""Nhà cung cấp AI giả cho kiểm thử E2E (chỉ dùng trong e2e/, không bao giờ trong production).

Trả lời như Anthropic /v1/messages và OpenAI /chat/completions, nội dung theo kịch bản đơn giản:
- lập kế hoạch: viết kết quả ngay (không dùng công cụ);
- nếu trong đề bài có góp ý của Owner: kết quả có câu "Đơn đặt trước 15 giờ được gửi sáng hôm sau".
- chuỗi mục tiêu (Sprint 4c-1): AI CEO giao Giám đốc Marketing; Giám đốc giao SEO rồi Nội dung (`after`); SEO đọc catalog + câu
  hỏi khách; Nội dung viết blog từ dàn ý của SEO và nhãn sản phẩm. Kết quả dựng từ dữ liệu có trong prompt.
- bộ trích xuất kiến thức (Sprint 5a): với tài liệu giao hàng, trả 2 mệnh đề có trích dẫn thật + 1 mệnh đề trích dẫn bịa
  (phải bị bỏ).
"""

from __future__ import annotations

import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

calls: list[dict] = []
AGENT_RE = re.compile(r"\(([a-z_]+)\), thuộc phòng")


def _plan(steps: list[tuple[str, str, dict]], summary: str) -> dict:
    return {
        "summary": summary,
        "steps": [{"tool": t, "action": a, "input": i, "why": ""} for t, a, i in steps],
        "output": None,
        "confidence": 0.85,
        "claims": [],
    }


def _data(prompt: str, marker: str) -> dict:
    m = re.search(re.escape(marker) + r"[^\n]*?<du_lieu>(.*?)</du_lieu>", prompt, re.S)
    return json.loads(m.group(1)) if m else {}


def chain(agent: str, prompt: str, compose: bool) -> dict | None:
    """Chuỗi mục tiêu Owner → CEO → Giám đốc Marketing → SEO → Nội dung."""
    out: dict
    if agent == "ai_ceo" and "Loại việc: goal" in prompt:
        if not compose:
            return _plan(
                [("task", "delegate", {"agent": "marketing_director", "title": "Kế hoạch nội dung SEO tháng 12", "task_type": "content_plan",
                                       "success_criteria": [{"type": "required_fields", "fields": ["summary"]}], "budget_usd": 1.0,
                                       "deadline_hours": 72})],
                "Giao phòng Marketing",
            )  # fmt: skip
        md = _data(prompt, 'Việc giao cho marketing_director "')
        out = {"summary": "Phòng Marketing báo: " + str((md.get("output") or {}).get("summary", ""))}
    elif agent == "marketing_director" and "Loại việc: content_plan" in prompt:
        if not compose:
            crit = [{"type": "required_fields", "fields": ["title", "body", "meta_description"]}, {"type": "max_len", "field": "title", "n": 60}]
            return _plan(
                [
                    ("task", "delegate", {"agent": "seo_agent", "title": "Chọn chủ đề và lập dàn ý từ dữ liệu website", "task_type": "seo_brief",
                                          "success_criteria": [{"type": "required_fields", "fields": ["topic", "product_id", "outline"]}],
                                          "budget_usd": 0.3, "deadline_hours": 24}),
                    ("task", "delegate", {"agent": "content_agent", "title": "Viết blog theo dàn ý SEO", "task_type": "blog", "after": [1],
                                          "input": {"publish": True}, "success_criteria": crit, "budget_usd": 0.4, "deadline_hours": 48}),
                ],
                "SEO lập dàn ý, Nội dung viết sau",
            )  # fmt: skip
        con = _data(prompt, 'Việc giao cho content_agent "')
        pub = con.get("bài") or {}
        out = {"summary": f'Đã viết "{(con.get("output") or {}).get("title")}", bài {pub.get("status")} lúc {pub.get("slot_at")}.'}
    elif agent == "seo_agent" and "Loại việc: seo_brief" in prompt:
        if not compose:
            return _plan([("site", "catalog", {}), ("site", "faq", {})], "Đọc danh mục và câu hỏi khách")
        cat, faq = _data(prompt, "site.catalog → succeeded"), _data(prompt, "site.faq → succeeded")
        p, q = cat["products"][0], (faq.get("unanswered") or [{}])[0]
        out = {"topic": f"Cách dùng {p['name']}", "product_id": p["id"], "outline": ["Cách dùng theo nhãn", "Mẹo pha", "Bảo quản"],
               "evidence": [f"Khách hỏi: {q.get('question')}", "tool:site.catalog"]}  # fmt: skip
    elif agent == "content_agent" and "Loại việc: blog" in prompt:
        brief = _data(prompt, 'seo_agent "')
        if not compose:
            return _plan([("site", "catalog", {"product_id": brief.get("product_id", 1)})], "Đọc nhãn sản phẩm")
        p = _data(prompt, "site.catalog → succeeded")["products"][0]
        body = (
            f"<p>Nhiều khách hỏi cách dùng {p['name']} sao cho đúng vị. Bài này gom lại những điều cần biết theo nhãn sản phẩm.</p>"
            f"<h2>Cách dùng theo nhãn</h2><p>{p.get('usage_guide')}</p>"
            "<h2>Mẹo nhỏ cho ly ngon hơn</h2><p>Dùng nước vừa sôi rồi để lắng chừng nửa phút. Tráng cốc bằng nước nóng trước khi pha để "
            "nhiệt không bị hụt. Rót chậm, chia làm nhiều lần, chờ từng lần thấm đều rồi mới rót tiếp. Uống trong khoảng mười lăm phút "
            "đầu để giữ hương thơm trọn vẹn nhất.</p><h2>Bảo quản sau khi mở hộp</h2><p>Đóng kín hộp ngay sau khi lấy, để nơi khô ráo, "
            "tránh nắng trực tiếp và tránh để gần bếp. Không để chung với đồ có mùi mạnh vì sản phẩm dễ hút mùi. Dùng thìa hoặc tay khô "
            "khi lấy để không bị ẩm.</p><h2>Pha cho cả nhà</h2><p>Muốn pha một bình lớn thì tăng số túi theo lượng nước, giữ nguyên thời "
            "gian hãm, khuấy nhẹ trước khi rót ra từng cốc để vị đều. Bình giữ nhiệt giúp trà ấm lâu mà không bị gắt.</p>"
            "<p>Cảm ơn anh chị đã tin dùng sản phẩm của Xưởng Trà Mộc.</p>"
        )
        out = {"title": f"Cách dùng {p['name']} cho đúng vị", "body": body, "product_id": p["id"],
               "meta_description": f"Hướng dẫn dùng {p['name']} theo đúng nhãn, kèm mẹo pha và bảo quản."}  # fmt: skip
    else:
        return None
    return {"output": out, "confidence": 0.9, "claims": []}


def answer(system: str, prompt: str) -> dict:
    title = (re.search(r"^Tiêu đề: (.*)$", prompt, re.M) or [None, ""])[1]
    if "bộ trích xuất kiến thức" in system:
        if "giao hàng nội thành" not in prompt:
            return {"claims": []}
        return {
            "claims": [
                {"title": "Thời gian giao nội thành", "claim": "Mộc Tâm giao hàng nội thành Hà Nội trong 24 giờ.",
                 "quote": "giao hàng nội thành Hà Nội trong 24 giờ", "topic": "giao_hang_noi_thanh", "category": "other"},
                {"title": "Miễn phí vận chuyển từ 500.000đ", "claim": "Đơn từ 500.000đ được miễn phí vận chuyển.",
                 "quote": "Đơn từ 500.000đ được miễn phí vận chuyển", "topic": "phi_van_chuyen", "category": "policy"},
                {"title": "Giao hỏa tốc 2 giờ", "claim": "Mộc Tâm giao hỏa tốc trong 2 giờ toàn quốc.",
                 "quote": "giao hỏa tốc trong 2 giờ toàn quốc", "category": "other"},
            ]
        }  # fmt: skip
    if "bộ kiểm duyệt nội dung" in system:  # bộ phân loại rủi ro của Content Gate
        return {"risk": "low", "reason": "nội dung thông tin thông thường"}
    if title.startswith("Review:"):  # Giám đốc Marketing review bài của cấp dưới
        return {
            "summary": "Đối chiếu tiêu chí",
            "steps": [],
            "output": {"verdict": "approve", "notes": "Rõ ràng, đúng chính sách."},
            "confidence": 0.9,
            "claims": [],
        }
    agent = (AGENT_RE.search(system) or [None, ""])[1]
    c = chain(agent, prompt, "Viết kết quả cuối" in prompt)
    if c is not None:
        return c
    if "Loại việc: faq" in prompt:
        out = {
            "title": "Xưởng có giao hàng trong ngày không?",
            "body": "Xưởng chưa giao trong ngày. Đơn đặt trước 15 giờ được đóng gói và gửi ngay sáng hôm sau, thường tới nơi sau 2–4 ngày.",
        }
        return {
            "summary": "Viết FAQ ngắn",
            "steps": [],
            "output": out,
            "confidence": 0.9,
            "claims": [],
        }
    if "Góp ý của Owner" in prompt:
        text = "Xưởng chưa giao trong ngày. Đơn đặt trước 15 giờ được gửi sáng hôm sau."
    else:
        text = "Xưởng chưa giao trong ngày ạ."
    out = {"title": title, "answer": text}
    if "Viết kết quả cuối" in prompt:
        return {"output": out, "confidence": 0.9, "claims": []}
    return {
        "summary": "Viết câu trả lời ngắn, thân thiện",
        "steps": [],
        "output": out,
        "confidence": 0.9,
        "claims": [],
    }


class H(BaseHTTPRequestHandler):
    def log_message(self, *a: object) -> None:
        pass

    def _json(self, code: int, body: object) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/__calls":
            return self._json(200, calls)
        self._json(404, {})

    def do_POST(self) -> None:
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        msgs = body.get("messages") or []
        system = body.get("system") or next((m["content"] for m in msgs if m.get("role") == "system"), "")
        prompt = msgs[-1]["content"] if msgs else ""
        calls.append({"path": self.path, "model": body.get("model")})
        text = json.dumps(answer(system, prompt), ensure_ascii=False)
        if self.path.endswith("/v1/messages"):
            return self._json(
                200,
                {
                    "content": [{"type": "text", "text": text}],
                    "usage": {"input_tokens": 900, "output_tokens": 150},
                },
            )
        if self.path.endswith("/chat/completions"):
            return self._json(
                200,
                {
                    "choices": [{"message": {"content": text}}],
                    "usage": {"prompt_tokens": 900, "completion_tokens": 150},
                },
            )
        self._json(404, {"error": "không hỗ trợ"})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
