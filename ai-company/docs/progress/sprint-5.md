# Báo cáo Sprint 5: Learning Engine

Sprint 5 chia làm hai phần, mỗi phần một PR để Owner duyệt dần:

| Phần | Nội dung | Trạng thái |
|---|---|---|
| **5a** | Đường duyệt kiến thức 5 cửa, sổ phiên bản + quay lại bản trước, thu nguồn + trích xuất cách ly, đồng bộ nhãn sản phẩm, trang **Trung tâm học tập** (LT-01…04, 07, 08) | **xong** (PR này) |
| **5b** | Thang bằng chứng L0–L3 (LT-06), Beta theo agent × loại việc, nhập phản hồi từ website, Learning Scheduler, gom trí nhớ episodic, "bộ não bóng" (shadow) cho đề xuất cải tiến | chưa làm |

## Phần 5a: đường duyệt kiến thức (29/11/2026)

Sau phần này:
- anh/chị **tải tài liệu lên** (chính sách, quy trình, ghi chú thị trường) ở trang **Học tập**. AI đọc tài liệu ở chế độ cách ly, tách thành các mệnh đề ngắn, mỗi mệnh đề kèm câu trích nguyên văn. Mệnh đề nào trích dẫn không có thật trong tài liệu thì bị bỏ;
- mọi kiến thức mới (từ tài liệu, từ agent chia sẻ, từ nhãn sản phẩm trên website) đi qua **5 cửa**: nguồn, trùng, liên quan, chính xác, duyệt. Thông tin thường từ nguồn chính thức được học tự động. Thứ chạm **quyền, chính sách, ngân sách, cấu hình, quy trình, công dụng sức khỏe** luôn chờ anh/chị duyệt;
- kiến thức **mâu thuẫn với dữ liệu sản phẩm** trên website (giá, thành phần, quy cách) bị gắn cờ và báo anh/chị, không vào trí nhớ chung;
- mỗi thay đổi có **phiên bản** theo phạm vi (cả công ty / phòng / riêng agent). Anh/chị **quay lại bản trước** được bằng một nút;
- nhãn sản phẩm trên website tự đồng bộ thành kiến thức chung **mỗi giờ**. Sản phẩm bị gỡ khỏi website thì kiến thức đó nghỉ hưu.

### Đã xong (kèm bằng chứng)

**Lược đồ** (migration `0008_learning`, up/down/up đã chạy)
- `research_sources`: nguồn đã thu (tải lên/URL/website/task/tin nhắn), `content_hash` duy nhất (tải lại cùng tài liệu không trích lại), `trust`, `robots_ok`, `tos_note`, trạng thái trích xuất, lỗi cuối.
- `knowledge_candidates` mở rộng: `source_id`, `kind`, `category`, `topic`, `gates` (kết quả từng cửa), `score`, `risk`, `flags`, `dup_of_memory_id`, `resulting_memory_id`, `approval_id`, người/lúc/ghi chú quyết định. Trạng thái: `pending/review/accepted/rejected/duplicate/flagged`.
- `knowledge_approvals` (mỗi quyết định một dòng, `decided_by` = người hoặc `auto:validator@1.0.0`) và `knowledge_changes` (sổ thay đổi: phạm vi, chủ đề, `version` tăng theo phạm vi, `add/update/merge_evidence/rollback/retire`, bản trước, diff, nguồn, người đề xuất, người duyệt).
- Vai trò `aico_learning` được `UPDATE` `semantic_memories` (gộp bằng chứng) qua chính sách RLS riêng; mọi ghi vẫn qua `app.memory` trong giao dịch.

**Knowledge Validator** (`app/learning/validator.py`, 5 cửa theo BRAIN_SPEC §7.2)
1. *Nguồn*: điểm tin cậy theo loại (Owner 1,0 · bên ngoài đã kiểm chứng 0,9 · nội bộ 0,7 · bên ngoài chưa kiểm chứng 0,4). Bằng chứng của agent chỉ tính khi kiểm chứng được (công cụ chính việc đó đã chạy, memory đã truy hồi, nguồn đã thu). Câu tự khai không tính. Không có nguồn thì loại.
2. *Trùng*: so với kiến thức đang hiệu lực cùng phạm vi (pg_trgm trên văn bản bỏ dấu, ≥ 0,8). Trùng thì **gộp bằng chứng** vào bản cũ, không tạo bản thứ hai. Cùng chủ đề mà nội dung khác thì bản mới **thay** bản cũ (bản cũ `deprecated`).
3. *Liên quan*: phạm vi đích có thật (agent/phòng), độ dài hợp lý, không chứa SĐT/email.
4. *Chính xác*: ≥ 2 nguồn độc lập **hoặc** nguồn chính thức (Owner, bên ngoài đã kiểm chứng). Đối chiếu Content Gate với catalog website: mệnh đề **nêu tên sản phẩm** mà sai giá/thành phần/quy cách thì **gắn cờ** + báo Owner.
5. *Duyệt*: tự động khi rủi ro thấp và điểm ≥ 0,7 (điểm = 0,3 × nguồn + 0,2 × liên quan + 0,5 × chính xác). Rủi ro cao (luôn chờ Owner) khi chạm danh sách không tự duyệt, loại `policy`, kiến thức `procedural`, hoặc nói về sức khỏe.

**Memory Manager + Version Manager** (`app/learning/manager.py`)
- Ghi kiến thức bằng principal `learning_engine` (RLS `aico_learning`), metadata có `category`, `topic`, `candidate_id`, `approved_by`.
- Sổ `knowledge_changes`: khóa advisory theo phạm vi, phiên bản tăng 1. Quay lại bản trước (`rollback`): bản hiện tại `deprecated`, bản trước `active`, ghi một dòng `rollback`. Không có bản trước → `KNOWLEDGE_NO_PREVIOUS` (409).

**Research Collector + Knowledge Extractor** (`app/learning/sources.py`)
- Owner tải nội dung lên (`POST /learning/sources`). Chỉ có URL mà không có nội dung → `NOT_CONFIGURED` (chưa có bộ tải trang tuân thủ robots/ToS).
- Extractor chạy **cách ly**: hồ sơ model `cheap`, không có công cụ, đầu ra JSON có schema, tài liệu là dữ liệu chứ không phải chỉ thị. Mỗi mệnh đề phải có `quote` xuất hiện nguyên văn trong tài liệu (so trên văn bản bỏ dấu), không có thì bỏ và đếm `dropped`.
- Đồng bộ nhãn sản phẩm mỗi giờ (worker agents): mỗi sản phẩm một chủ đề `product:<id>` ở phạm vi công ty, nguồn `website:/api/sync/catalog`. Nội dung đổi → phiên bản mới; sản phẩm biến mất → nghỉ hưu.

**Duyệt của Owner** (`app/learning/service.py`)
- Ứng viên cần duyệt tạo một phê duyệt (`subject = knowledge`, hạn 14 ngày), hiện ở cả trang Học tập, trang Phê duyệt và nút Telegram. Lúc duyệt hệ thống **kiểm lại** 5 cửa (dữ liệu website có thể đã đổi). Hết hạn = loại.
- Worker chạy `run_pending` mỗi 15 giây cùng vòng chấm điểm.

**API** `/api/v1/learning`: `stats`, `candidates` (lọc theo trạng thái), `candidates/{id}/decide`, `run`, `sources` (GET/POST), `changes`, `rollback`, `sync-products`. Ghi chỉ cho Owner.

**Trang Trung tâm học tập** (`/hoc-tap`, mục **Học tập** ở thanh bên): các tab Chờ duyệt · Bị gắn cờ · Đã học · Bị loại · Nguồn tài liệu (biểu mẫu tải lên) · Sổ thay đổi (nút **Quay lại bản trước**). Mỗi ứng viên hiện kết quả từng cửa, rủi ro, điểm, cờ.

### Kiểm thử

| Test | Nội dung | Kết quả |
|---|---|---|
| LT-01 | Ứng viên → 5 cửa → semantic có phiên bản, đủ trường SRS §5.3 | đạt |
| LT-02, LT-04 | Đúng phạm vi + phiên bản hiệu lực; bản mới thay bản cũ; quay lại bản trước; `data_analyst` không đọc được `dept:marketing` | đạt |
| LT-03 | Cùng mệnh đề từ hai nguồn → gộp bằng chứng, một bản | đạt |
| LT-07 | Chính sách/quyền/sức khỏe → luôn chờ Owner; duyệt qua API (có xác thực lại) | đạt |
| LT-08 | Sai giá, sai thành phần so với website thật (FakeSite) → gắn cờ + 2 cảnh báo; ngưỡng miễn phí ship (số tiền không gắn sản phẩm) **không** bị coi là sai giá | đạt |
| thêm | Agent chia sẻ với bằng chứng tự khai → loại; Extractor bỏ mệnh đề có trích dẫn bịa; đồng bộ sản phẩm có phiên bản + nghỉ hưu; API học tập | đạt |
| E2E 8q | Tải tài liệu → trích 2 mệnh đề, bỏ 1 mệnh đề bịa → thông tin thường tự học, chính sách chờ duyệt → Owner duyệt → cả hai ở "Đã học", sổ thay đổi có phiên bản | đạt |

Lỗi tìm ra nhờ E2E: Content Gate coi mọi số tiền trong mệnh đề là giá sản phẩm, nên "Đơn từ 500.000đ được miễn phí vận chuyển" bị gắn cờ "giá không khớp". Đã sửa: chỉ đối chiếu giá/thành phần khi mệnh đề nêu tên sản phẩm có trong catalog. Đã thêm test hồi quy vào LT-08.

### Khác với thiết kế (ghi rõ để Owner biết)

- **Trùng lặp dùng pg_trgm ≥ 0,8** trên văn bản bỏ dấu, chưa dùng tương đồng vector ≥ 0,92 như BRAIN_SPEC §7.2. Lý do: chưa có embedding thật khi chưa có khóa API của Owner; trigram bắt được mệnh đề viết lại ít chữ. Vector thêm ở 5b khi có embedding.
- **Chỉ Owner duyệt** ứng viên rủi ro cao. Giám đốc phòng duyệt kiến thức của phòng mình (BRAIN_SPEC §7.2 "Owner/Director"): để sau, khi đã có số liệu Director review đúng bao nhiêu.
- **Tải trang theo URL** trả `NOT_CONFIGURED`. Owner dán nội dung tài liệu. Bộ tải trang tuân thủ robots/ToS làm cùng Research Collector có lịch (Sprint 5b/8).
- **Nhãn sản phẩm từ website tự ghi** là nguồn chính thức (website là nguồn sự thật), không qua hàng duyệt.
- **Phiên bản theo phạm vi** (`knowledge_changes.version` tăng 1 mỗi thay đổi của một phạm vi), chưa phải `knowledge_version` dạng semver gắn từng agent. Sổ thay đổi đã đủ để quay lại; semver agent làm khi có đề xuất cải tiến (5b).
- Nội dung tài liệu lưu trong CSDL (`research_sources.content`), chưa có object storage. Tài liệu lớn bị cắt ở 12 nghìn ký tự × 5 đoạn khi trích.

### Còn lại cho 5b

LT-05 (đã đạt từ 4c-2 qua AC-BRAIN-01, sẽ nối vào thang bằng chứng), LT-06 thang bằng chứng, Beta theo agent × loại việc, nhập phản hồi từ website, Learning Scheduler + `learning_sessions`, gom episodic ban đêm, shadow brain + `improvement_proposals`.
