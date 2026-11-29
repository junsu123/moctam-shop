# Kết quả nghiệm thu: AI Marketing Company

Báo cáo nghiệm thu theo TEST_PLAN §5 (giống `docs/KET-QUA-NGHIEM-THU.md` của website). Mỗi lần chạy lại thì cập nhật bảng.

## AC-BRAIN-01: agent học từ góp ý qua khởi động lại (BRAIN_SPEC §11)

| Bản | Agent | Kết quả | Chạy ở | Ngày |
|---|---|---|---|---|
| Model giả (tất định) | `content_agent` (FAQ) | **đạt** | CI, `backend/tests/test_ac_brain.py` | 29/11/2026 (Sprint 4c-2) |
| Model giả (tất định) | `seo_agent` (dàn ý SEO) | **đạt** | CI, `backend/tests/test_ac_brain.py` | 29/11/2026 (Sprint 4c-2) |
| Model thật (eval hằng đêm) | SEO, Nội dung | chưa chạy | cần khóa API thật của Owner | |
| 13 agent còn lại | | chưa chạy | Sprint 6–7 | |

Kịch bản đã chạy, cho từng agent:

| Bước | Kiểm tra | Bằng chứng trong test |
|---|---|---|
| 1. Phiên 1: Owner **từ chối** kèm góp ý (vd "Meta description phải có tên sản phẩm Trà gừng mật ong") + kiểm tra tự động `contains` | Có episodic "Bài học: …" chứa góp ý và kiểm tra; có `experience_records` | truy vấn `agent_memories` + `episodic_memories` theo `task_id` phiên 1 |
| 2. Khởi động lại toàn hệ thống | Đóng đồ thị LangGraph, pool kết nối, bộ đánh thức | `graph.close()`, `db.dispose()`, `engine.reset_kick()` |
| 3a. Phiên 2 (việc tương tự): truy hồi | `memory_access_log` của phiên 2 có đúng `memory_id` phiên 1 | so sánh id |
| 3b. Ngữ cảnh gửi model | prompt lập kế hoạch có `[mem:<id>]` và nguyên văn góp ý | đọc lời gọi model giả |
| 3c. Đầu ra qua kiểm tra của góp ý | Bản đầu thiếu → tự kiểm tra trượt (`verify_failed`) → agent sửa → `verify_ok`; đầu ra cuối qua `contains` | `task_logs` + `checks.check` |
| 4. Evaluation độc lập | Điểm phiên 2 (Owner duyệt) > phiên 1 (Owner từ chối); giám khảo là model khác, không phải agent | `experience_records.score`, `evaluation_results` |
| 5. Trí nhớ riêng | `social_agent` truy hồi cùng câu hỏi không thấy `memory_id` đó | `retrieval.retrieve` của agent khác |
