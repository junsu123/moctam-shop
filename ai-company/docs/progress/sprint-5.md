# Báo cáo Sprint 5: Learning Engine

Sprint 5 chia làm ba phần, mỗi phần một PR để Owner duyệt dần:

| Phần | Nội dung | Trạng thái |
|---|---|---|
| **5a** | Đường duyệt kiến thức 5 cửa, sổ phiên bản + quay lại bản trước, thu nguồn + trích xuất cách ly, đồng bộ nhãn sản phẩm, trang **Trung tâm học tập** (LT-01…04, 07, 08) | **xong** (PR #16) |
| **5b** | Thang bằng chứng L0–L2 (LT-06), độ tin cậy Beta theo agent × loại việc, nhập phản hồi nhân viên trên website, mẫu sửa lặp lại → quy tắc phong cách, Learning Scheduler + phiên học, gom trí nhớ cũ | **xong** (PR này) |
| **5c** | Đề xuất cải thiện bộ não (`improvement_proposals`) + chạy bóng (shadow) trên việc thật, so sánh điểm, Owner thăng hạng | chưa làm |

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

## Phần 5b: học từ kết quả và từ phản hồi (02/12/2026)

Sau phần này:
- AI **rút bài học từ kinh nghiệm** của chính nó, chỉ khi đủ bằng chứng. Mỗi việc đã được chấm điểm độc lập là một mẫu. Hệ thống so sánh điểm theo từng đặc điểm của việc (loại bài, độ dài, có gắn sản phẩm, tiêu đề dạng câu hỏi, khung giờ đăng, phiên bản bộ não, có nhận kết quả việc trước).
  - Từ 10 mẫu và khác biệt vượt mức nhiễu: thành **bài học L2**, ghi rõ "**tương quan**, chưa phải nhân quả", có hạn xem lại 60 ngày.
  - Ít mẫu hơn: chỉ là **gợi ý L1**, có nhãn "chưa kiểm chứng".
  - Bài học nằm trong **trí nhớ riêng** của agent đó, có phiên bản. Hết bằng chứng thì tự nghỉ hưu.
- **Nhân viên duyệt bản nháp AI trên website** (duyệt nguyên văn / sửa rồi đăng / từ chối / gỡ) giờ được tính:
  - vào điểm của việc đó;
  - thành ghi chú hướng dẫn cho lần sau của agent;
  - thành **độ tin cậy** theo từng agent × loại việc (Beta, 90 ngày), hiện ở tab Đánh giá của từng agent.
- Cùng một ý góp ý lặp lại **từ 3 lần, ở 3 việc khác nhau** (trên website hoặc khi anh/chị review) → thành **ứng viên quy tắc phong cách**, luôn chờ anh/chị duyệt.
- **Phiên học**:
  - mỗi tối sau 21:30;
  - ngay khi một agent có 2 việc bị từ chối;
  - hoặc khi anh/chị bấm **Học ngay**.

  Một phiên nhập phản hồi website, chạy thang bằng chứng, **gom trí nhớ cũ hơn 90 ngày** thành bản tóm tắt (giữ nguyên văn mọi góp ý và kiểm tra đi kèm), và liệt kê lỗ hổng (việc bị từ chối kèm góp ý).

### Đã xong (kèm bằng chứng)

**Lược đồ** (migration `0009_learning_5b`, up/down/up đã chạy)
- `website_feedback`: mỗi bản nháp/bài AI có `client_ref` `co:…`, nối về task (qua `publish_queue` hoặc khóa chống trùng của công cụ `site.draft`), trạng thái, ghi chú, đã áp dụng chưa.
- `experience_lessons`: thống kê của từng phép so sánh (cỡ mẫu, chênh lệch, khoảng tin cậy bootstrap, P(tốt hơn) Beta, p hoán vị, số phép so sánh, gây nhiễu, mức, mục trí nhớ, hạn xem lại).
- `learning_sessions`: phiên học (`schedule/failure/owner`), mỗi phạm vi chỉ một phiên chạy cùng lúc.

**Thang bằng chứng** (`app/learning/evidence.py`, tính thuần, tất định)
- L1: nhóm ≥ 3 mẫu, ≥ 75 % cùng chiều, chênh ≥ 0,1 điểm, p hoán vị ≤ 0,1; mỗi (agent, loại việc) giữ tối đa 2 gợi ý.
- L2: ≥ 10 mẫu (mỗi nhóm ≥ 4), chênh ≥ 0,1 điểm, khoảng tin cậy bootstrap không chứa 0 **hoặc** P(tốt hơn) Beta đủ cao (như BRAIN_SPEC), **và** kiểm định hoán vị p ≤ 0,05/k (k = số phép so sánh đã thử, hiệu chỉnh Bonferroni).
- Gây nhiễu được ghi trong bài học: hai nhóm lệch thời gian, có mẫu trong dịp Tết, và dòng "chưa có dữ liệu để loại trừ: Flash Sale, ngân sách quảng cáo, sản phẩm hết hàng".
- Câu chữ bài học là mẫu cố định (không dùng LLM); kiểm tra tất định chặn từ nhân quả ("vì", "nên", "khiến", "giúp", "dẫn đến"…).

**Experience Evaluator** (`app/learning/experience.py`): đặc trưng chỉ lấy từ dữ liệu có thật của việc (không có thì bỏ trống, không đoán). Ghi qua `learning.manager` (phiên bản trong `knowledge_changes`, người duyệt `auto:experience@1.0.0`). Chỉ ghi lại khi đổi mức, cỡ mẫu tăng ≥ 20 % hoặc gần hạn xem lại.

**Phản hồi website** (`app/learning/feedback.py`): worker nhập mỗi giờ + trong phiên học. Evaluation (`rules.yaml` 1.1.0) tính phản hồi nhân viên khi Owner chưa kết luận; nhân viên gỡ bài luôn tính là không đạt.

**Quy tắc phong cách** (`app/learning/style.py`): gom ghi chú theo từ khóa đã bỏ dấu (Jaccard ≥ 0,5). Ứng viên loại **quy trình** đi qua 5 cửa; Validator 1.1.0 nhận bằng chứng `feedback:` và `review:`.

**Gom trí nhớ** (`app/learning/consolidate.py` + `store.consolidate_episodes`): theo (loại việc, tháng), nhóm ≥ 3. Bản gốc chuyển `retired`; bản tóm tắt giữ `metadata.checks` để AC-BRAIN-01 vẫn đúng sau khi gom.

**API**: `GET /learning/lessons`, `GET/POST /learning/sessions` (Học ngay), `POST /learning/feedback/import`; `GET /agents/{key}/evaluation` thêm `reliability`.

**Giao diện**: trang Học tập thêm tab **Bài học từ kinh nghiệm** và **Phiên học** (nút Học ngay, kết quả, lỗ hổng); tab Đánh giá của agent thêm bảng **Độ tin cậy theo loại việc**; nhãn "Nhân viên sửa rồi đăng / từ chối / gỡ bài".

### Kiểm thử

| Test | Nội dung | Kết quả |
|---|---|---|
| LT-06 (thuần) | 2 mẫu → không bài học; 10 mẫu nhiễu → không L2; trên 150 bộ nhiễu số bộ "ra" L2 ≤ cận Binomial (13); hiệu ứng thật → L2 nhãn "tương quan", không từ nhân quả, tất định | đạt |
| LT-06 (CSDL) | 30 việc thật trong CSDL → L2 vào trí nhớ riêng `agent:content_agent` (RLS: Data Analyst không đọc được), có phiên bản; chạy lại không ghi thêm; hiệu ứng biến mất → nghỉ hưu | đạt |
| phản hồi website | 5 mục từ website giả: từ chối/sửa nối đúng task (kể cả `client_ref` bị cắt ở 80 ký tự), bài AI tự đăng không tính là duyệt, mục của văn phòng AI cũ bị bỏ qua; chấm lại + ghi chú; chạy lại không áp dụng lần hai; nhân viên gỡ bài → `web_retracted` | đạt |
| độ tin cậy | 3 duyệt + 1 sửa + 1 từ chối → 3,6 đạt / 1,4 không đạt, kỳ vọng 4,6/7 | đạt |
| quy tắc phong cách | 4 góp ý giống nhau (3 website + 1 review) → 1 ứng viên quy trình `dept:marketing` chờ duyệt; 2 góp ý giống nhau → chưa; chạy lại không đề xuất trùng | đạt |
| gom trí nhớ | 5 trải nghiệm 120 ngày trước → 1 bản tóm tắt giữ nguyên góp ý + kiểm tra; truy hồi trả bản tóm tắt, không trả bản gốc; bản mới không bị gom | đạt |
| Scheduler + API | hẹn 21:30; sau 2 việc bị từ chối → phiên `failure`, cách nhau 6 giờ; Học ngay cho cả công ty / một agent; đang chạy → 409 | đạt |
| E2E 8t–8u | Owner bấm Học ngay → toast + thẻ phiên học "Xong", phản hồi website; tab Bài học hiện giải thích thang bằng chứng | đạt |

**Lỗi thiết kế tìm ra nhờ mô phỏng** trước khi viết test: chỉ dùng khoảng tin cậy bootstrap percentile **hoặc** Beta như BRAIN_SPEC thì **20–30 %** bộ dữ liệu nhiễu (10–40 mẫu) "ra" bài học L2. Lý do là nhóm 4–7 mẫu làm khoảng bootstrap hẹp giả tạo, cộng với việc thử nhiều đặc trưng cùng lúc. Đã thêm kiểm định hoán vị + Bonferroni làm điều kiện bắt buộc: còn 2–6 %, đúng mức α thiết kế. Đổi lại, hiệu ứng thật +0,2 điểm cần khoảng 30 mẫu mới phát hiện được một nửa số lần. Ít mẫu thì hệ thống chọn **không học** thay vì học sai.

### Khác với thiết kế (ghi rõ để Owner biết)

- **Thêm kiểm định hoán vị** làm điều kiện bắt buộc cho L2 (lý do ở trên). Bootstrap và Beta vẫn được tính và hiện cho anh/chị xem.
- **Không tự sinh L3**: L3 cần thí nghiệm đối chứng đăng ký trước do Growth Director thiết kế (Sprint 7).
- **Phản hồi của nhân viên website được tính là phản hồi người.** BRAIN_SPEC §8 ghi "chỉ tính Owner" để loại review của agent cấp trên; §7.4 lại coi việc nhân viên sửa nháp là kênh học. Owner kết luận thì Owner được ưu tiên.
- **Không có bản diff khi nhân viên sửa**: website chỉ trả ghi chú duyệt, nên mẫu sửa lặp lại được gom từ ghi chú, chưa từ diff. Muốn có diff phải thêm trường vào `/api/sync/feedback` ở `web/` (PR riêng).
- **Gom trí nhớ không xóa sau 12 tháng**: bản gốc chỉ `retired`. Vai trò `aico_learning` chưa có quyền xóa; việc xóa theo hạn giữ để Sprint 9 (cùng sao lưu).
- **Đặc trưng còn ít** (7 đặc trưng đọc được từ dữ liệu hiện có). Số liệu kinh doanh (GSC, thời gian đọc) vào khi có tích hợp ở Sprint 8.
- **Tiêu chí thoát Sprint 5 "một bài học L2 từ dữ liệu thật"** chưa đạt: cần chạy thật với khóa API của anh/chị và từ 10 việc đã chấm mỗi loại. Test đã chứng minh đường đi trên CSDL thật; con số thật sẽ ghi vào đây khi có.
- **Bộ não bóng + đề xuất cải thiện** tách sang 5c: cần runtime chạy lại một việc với bộ não khác mà không tác động ra ngoài, đủ lớn để thành một PR riêng.
