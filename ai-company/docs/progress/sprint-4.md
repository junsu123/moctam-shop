# Báo cáo Sprint 4: Orchestration + lát cắt dọc

Sprint 4 lớn nhất kế hoạch (L+), chia làm nhiều phần, mỗi phần một PR để Owner duyệt dần (4c tách đôi ngày 29/11 cho PR vừa sức review):

| Phần | Nội dung | Trạng thái |
|---|---|---|
| **4a** | Task Engine, Message Bus, đồ thị nhận thức LangGraph, worker, đối soát, lịch tự động, trang Việc, văn phòng trực tiếp | **xong** (PR #12) |
| **4b** | Website thêm API xuất bản/gỡ bài, Content Gate, hàng chờ + lịch đăng 3 giai đoạn, nút Telegram có chữ ký, trang Xuất bản | **xong** (PR #13) |
| **4c-1** | Lát cắt dọc Owner → CEO → Giám đốc Marketing → SEO rồi Nội dung **trên dữ liệu thật** của website → xuất bản → học từ phản hồi (IT-ORCH-02) | **xong** (PR này) |
| **4c-2** | Giải quyết bất đồng (IT-A2A-03), Evaluation bản đầu, bản giọng văn thương hiệu, AC-BRAIN-01 cho SEO và Nội dung, IT-ORCH-01 | **xong** (PR #15) |

Báo cáo này được bổ sung sau mỗi phần; phần tổng kết Sprint ở cuối tệp.

## Phần 4a: bộ máy chạy việc (27–28/11/2026)

Sau phần này, agent **làm việc thật** theo đồ thị nhận thức.

Owner (hoặc agent cấp trên, hoặc lịch tự động) giao việc. Agent tự đi qua các bước:
1. nhớ lại kinh nghiệm;
2. lập kế hoạch;
3. kiểm quyền từng bước;
4. dùng công cụ được phép hoặc giao tiếp việc;
5. tự kiểm tra;
6. nộp review hoặc xin duyệt;
7. ghi trải nghiệm vào trí nhớ riêng.

Mọi bước hiện trực tiếp trên dashboard. Tắt máy giữa chừng thì chạy tiếp đúng chỗ, không làm lại việc đã làm.

### Đã xong (kèm bằng chứng)

**Task Engine (`app/tasks/engine.py`, migration `0005_tasks`)**
- 9 trạng thái của SRS. Chuyển trạng thái được kiểm trong mã và bằng trigger của CSDL; ghi sai thì CSDL từ chối (UT-TASK-01).
- Phụ thuộc giữa các việc, phát hiện vòng lặp (UT-TASK-02).
- Hợp đồng giao việc giữa agent (UT-TASK-03):
  - bắt buộc có tiêu chí thành công đo được, ngân sách, hạn chót;
  - ngân sách việc con ≤ phần còn lại của việc cha; hạn chót và cấp tự chủ không vượt việc cha;
  - cây việc sâu tối đa 4 tầng, mỗi việc tối đa 6 việc con;
  - chống vòng lặp: cùng người giao, người nhận, loại việc quá 3 lần/giờ thì chặn.
- Nhận việc bằng lease (UT-TASK-04):
  - ưu tiên việc khẩn;
  - mỗi agent một việc một lúc;
  - agent tạm dừng không nhận việc;
  - worker chết thì lease hết hạn và worker khác nhận lại.
- Thử lại có giãn cách (30 s, 60 s, …) với lỗi tạm thời. Hết lượt thì báo lỗi cho cấp trên qua message `error_report` (UT-TASK-05).
- Hủy việc lan xuống mọi việc con; yêu cầu duyệt đang chờ của chúng cũng bị hủy (UT-TASK-06).

**Message Bus (`app/tasks/bus.py`)**
- Có đủ 8 loại message của SRS §6.1.
- Bảng `agent_messages` đồng thời là outbox:
  - ghi cùng giao dịch với thay đổi gây ra nó;
  - giao ít nhất một lần, có thử lại;
  - nhận trùng thì bỏ qua (IT-A2A-01).
- Message sai hợp đồng không thử mãi, và việc cha không bị chờ mãi.
- `knowledge_sharing` chỉ vào hộp ứng viên, không ghi thẳng vào trí nhớ của ai (IT-A2A-04).

**Đồ thị nhận thức (`app/tasks/runtime.py`, `app/tasks/graph.py`)**
- Thứ tự các nút: đọc việc → nhớ lại → lập kế hoạch → kiểm quyền → làm từng bước → chờ việc đã giao → soạn kết quả → tự kiểm tra → review/duyệt → ghi trải nghiệm.
- Mỗi việc chạy theo bộ não được ghim lúc tạo. Model được gọi theo hồ sơ của bộ não qua Model Gateway; chi phí cộng vào việc ngay khi gọi.
- Policy Engine chặn một bước → agent lập lại kế hoạch (tối đa 2 lần) → vẫn bị chặn thì báo lỗi; bước bị chặn không chạy.
- Tự kiểm tra là kiểm tra **tất định**, không tự chấm điểm. Có các loại tiêu chí:
  - đủ trường, độ dài;
  - phải có hoặc không được có cụm từ;
  - giá trị hợp lệ;
  - số mục;
  - kiểm tra kèm theo góp ý cũ trong trí nhớ.
- Chưa đạt thì làm lại kèm danh sách vấn đề (IT-LG-01).
- Giao việc cho agent khác:
  - việc con được tạo qua Message Bus;
  - việc cha dừng chờ, xong thì chạy tiếp với kết quả của việc con;
  - việc con được người giao review: cấp trên nhận một việc "Review" riêng. Kết luận "sửa lại" kèm góp ý và kiểm tra thì việc con làm lại theo góp ý;
  - góp ý thành "Bài học" trong trí nhớ riêng của agent (IT-A2A-02).
- Checkpoint lưu trong Postgres sau từng nút:
  - worker bị giết giữa chừng thì worker khác chạy tiếp từ nút dở;
  - công cụ đã chạy không chạy lại (IT-REC-01);
  - đang chờ duyệt mà khởi động lại cả hệ thống thì vẫn chờ, duyệt xong mới chạy tiếp (IT-REC-02).
- Owner từ chối kèm góp ý thì việc bị hủy, và góp ý thành trải nghiệm của agent.

**Worker, đối soát, lịch**
- Dịch vụ `worker` (`python -m app.workers.agents`) chạy tối đa 3 việc song song. RAM đo được khoảng 135 MB khi rảnh; giới hạn trong compose là 384 MB.
- Đối soát chạy mỗi 5 phút (IT-LG-03):
  - nhận lại việc mất worker;
  - chuyển lỗi việc quá giờ;
  - hủy việc có yêu cầu duyệt hết hạn (im lặng không phải là đồng ý);
  - báo checkpoint mồ côi; dọn checkpoint cũ hơn 30 ngày;
  - báo việc quá hạn chót.
- Lịch tự động bằng cron 5 trường theo giờ Việt Nam. Máy tắt rồi bật lại trong vòng 24 giờ thì chạy bù **một** lần, không dồn (IT-REC-03).

**API và Control Center**
- API mới:
  - `/tasks`: danh sách, thống kê, chi tiết từng bước, giao việc, hủy, chạy lại, Owner review;
  - `/tasks/{id}/state`: chẩn đoán checkpoint;
  - `/live`;
  - `/schedules`.
- Trang **Việc** (thanh bên) có 4 tab: Đang chạy, Chờ duyệt/review, Xong, Lỗi/đã hủy. Có hộp "Giao việc" để chọn agent, việc, thế nào là xong, ngân sách, hạn chót, có cần review hay duyệt không.
- Trang một việc:
  - tóm tắt trạng thái, chi phí, hạn chót, lượt thử;
  - khung **review của Owner**: duyệt, yêu cầu sửa (bắt buộc ghi góp ý), từ chối;
  - 4 tab: Từng bước, Kết quả, Việc con/review, Trao đổi/công cụ.
- **Diễn biến** có thêm tab "Bước của agent" (mọi bước của mọi việc, trực tiếp) và tab **Văn phòng**:
  - mỗi agent một bàn làm việc: đang làm việc gì, ở bước nào, bao nhiêu việc chờ, xong bao nhiêu trong 24 giờ;
  - trên cùng là những gì đang chờ anh/chị.
- Trang agent có thêm tab **Việc**.

### Kiểm chứng

| Bộ test | Đạt |
|---|---|
| `test_tasks.py`: UT-TASK-01…07, IT-REC-03, IT-A2A-01, IT-A2A-04 | 11 |
| `test_runtime.py`: IT-LG-01, IT-REC-01, IT-REC-02 (duyệt và từ chối), Policy chặn → lập lại kế hoạch, IT-A2A-02 (giao việc → review → sửa → duyệt → việc cha chạy tiếp), IT-LG-03 | 7 |
| `test_api_tasks.py`: Owner giao việc, review hai vòng, hủy/chạy lại, văn phòng, lịch | 3 |

- Toàn bộ backend: **151 test đạt**. ruff, ruff format, mypy strict đều sạch. Frontend: tsc, eslint, build đạt.
- **E2E đạt.** E2E chạy thêm một "nhà cung cấp AI giả" (chỉ trong `e2e/`) để agent chạy thật mà không tốn tiền. Luồng thêm:
  1. Owner giao việc cho Chăm sóc khách, có review;
  2. agent làm qua đủ đồ thị;
  3. Owner yêu cầu sửa "nói rõ giờ chốt đơn là 15 giờ";
  4. agent sửa đúng theo góp ý;
  5. Owner duyệt, việc xong;
  6. Văn phòng hiện "1 xong trong 24 giờ"; trí nhớ của agent có "Bài học".

### Lệch so với kế hoạch (ghi trung thực)

| Kế hoạch | Thực tế | Lý do |
|---|---|---|
| Dramatiq làm hàng đợi đánh thức (ADR-04) | Bảng `tasks` + lease là hàng đợi; Redis chỉ đánh thức | Ít thành phần và RAM hơn, trạng thái chỉ ở một nơi. ADR-04 đã ghi cập nhật |
| `task_assignments`, `task_outputs`, `task_messages` | Chưa tạo | Lịch sử nằm trong `task_logs`, message có `task_id`, bản nháp trong `output_data`. Tạo khi cần |
| Chuyển trạng thái của SRS | Thêm IN_PROGRESS → PENDING (chờ việc con) và ASSIGNED → PENDING | Việc cha chờ việc con không giữ worker. DATABASE_SCHEMA đã sửa |
| Working memory trên Redis cho từng task | Trạng thái làm việc nằm trong checkpoint LangGraph | Một nguồn sự thật, sống qua khởi động lại. Lớp Redis từ Sprint 3 vẫn còn cho việc cần chia sẻ nhanh |

## Phần 4b: tự xuất bản FAQ/blog (28/11/2026)

Sau phần này, agent viết FAQ/blog **đăng thẳng lên website**, theo đúng 5 lớp chặn của ADR-16. Anh/chị nhận link qua Telegram và gỡ được bằng một nút.

Đường đi của một bài:
1. Owner (hoặc cấp trên) giao việc "Viết FAQ/blog và đăng lên website".
2. Agent viết, tự kiểm tra (bài FAQ/blog tự có tiêu chí "có tiêu đề và nội dung").
3. **Giám đốc Marketing review** (lớp 2). Chưa đạt thì agent sửa theo góp ý.
4. Review đạt → nút `publish` của đồ thị gọi `site.publish`.
5. **Content Gate** (lớp 1) chạy *trước* Policy Engine:
   - cụm rủi ro, so sánh đối thủ, giá không khớp website, SĐT/email, mã HTML lạ → **chặn**, gửi thành bản nháp chờ nhân viên duyệt và báo Telegram;
   - chủ đề sức khỏe, dị ứng, giá, khuyến mãi, hoặc bộ phân loại (model rẻ) thấy rủi ro vừa/cao → **Owner duyệt** (lớp 3) bằng nút Duyệt/Từ chối trên Telegram hoặc dashboard. Không trả lời trong 72 giờ thì việc bị hủy.
6. Bài vào **hàng chờ**, được xếp vào khung giờ kế tiếp của lịch đăng (lớp 4).
7. Đến giờ: Content Gate chạy lại với dữ liệu website mới nhất → gọi website.
8. **Website kiểm lần cuối** (lớp 5): khóa `content:publish`, hạn mức ngày, giờ đăng, `info_version`, bộ lọc HTML.
9. Telegram gửi link kèm nút **Gỡ bài** và **Góp ý**.

### Đã xong (kèm bằng chứng)

**Website (`web/`)**
- Migration `010_ai_publish.sql`:
  - cột `contents.published_by` (`staff`/`ai`);
  - bảng `ai_publications`: mỗi lần AI đăng/gỡ, khóa chống trùng `client_ref` theo từng khóa API;
  - cài đặt `ai_publish_enabled`, hạn mức ngày FAQ 3 / blog 1, giờ đăng `07:00-21:30`.
- `POST /api/sync/publish` và `POST /api/sync/unpublish` (`app/src/Domain/AiPublisher.php`), phạm vi `content:publish`:
  - mã lỗi: `AI_PUBLISH_DISABLED` 423, `AI_PUBLISH_HOURS` 409, `AI_PUBLISH_QUOTA` 429 (đếm theo ngày giờ Việt Nam, có khóa dòng nên gửi song song cũng không vượt), `SOURCE_OUTDATED` 409;
  - chỉ gỡ được bài AI đăng; bài nhân viên đăng → `FORBIDDEN`;
  - đăng/gỡ đều ghi audit và báo về `/feedback` (`approved`/`retracted`) để agent học.
- Trang Khóa API có thêm phạm vi `content:publish`.
- Ca nghiệm thu **AT-09'** trong `web/tests/acceptance.php`. Toàn bộ **27/27 ca đạt**.
- `web/tests/it_server.sh` dựng website thật (PHP + MariaDB, CSDL tên chứa `test`) cho kiểm thử tích hợp; CI dùng script này.

**Content Gate (`app/content/gate.py`)**
- Kiểm tra tất định, so khớp nguyên cụm có dấu; với cụm từ hai chữ trở lên thì viết không dấu cũng bị bắt. Không bắt nhầm kiểu "gần" ↔ "gan", "thân" ↔ "thận", "gia đình" ↔ "giá".
- Giá nêu trong bài (65.000đ, 65k, 65 nghìn) phải khớp `list_price` trên website.
- Bộ phân loại rủi ro là bước phụ, dùng hồ sơ model `cheap`. Lỗi model → coi là "chưa rõ" → Owner duyệt (không tự cho qua).
- Từ điển sửa được trong dashboard (chỉ Owner), có ô "Thử một đoạn văn".

**Hàng chờ và lịch đăng (`app/content/publishing.py`, migration `0006_publishing`)**
- Lịch 3 giai đoạn đúng bảng ADR-16, là cài đặt (không hardcode). Khung 7:00–21:30, cách nhau ≥ 3 giờ, ngày nghỉ.
- Worker kiểm hàng chờ mỗi 30 giây:
  - máy tắt qua giờ đăng hơn 30 phút → **không đăng muộn**, xếp sang khung kế tiếp;
  - website báo hết hạn mức hoặc ngoài giờ → xếp lại; dữ liệu nguồn đổi, khóa sai → chặn; lỗi mạng → thử lại tối đa 5 lần.
- Tự lên giai đoạn (2 tuần rồi 4 tuần, có bài đăng, tỉ lệ gỡ < 10%) và báo Telegram. Owner gỡ ≥ 2 bài trong 7 ngày → lùi một giai đoạn.
- Bài bị gỡ → "Bài học: bài bị gỡ" (kèm lý do) vào trí nhớ riêng của agent viết. Góp ý → "Bài học: góp ý".

**Telegram có nút (`app/telegram/buttons.py`)**
- Nút Duyệt/Từ chối cho yêu cầu duyệt rủi ro thấp/vừa; Gỡ bài/Góp ý cho bài đã đăng. Việc rủi ro cao **không có nút**, chỉ duyệt trên dashboard + 2FA.
- Mỗi nút là một mã ngẫu nhiên lưu trong CSDL, kèm chữ ký HMAC; dùng một lần; gắn đúng chat; digest nội dung phải khớp; bấm một nút thì các nút cùng việc hết hiệu lực. Chỉ chat có quyền duyệt mới nhận nút.
- Lệnh `/tamdung xuatban` và `/tieptuc xuatban` (chỉ chat có quyền duyệt); `/trangthai` hiện giai đoạn và tình trạng tạm dừng.

**Control Center**
- Trang **Xuất bản** (thanh bên) có các tab:
  - Sắp đăng, Đã đăng, Bị chặn (kèm lý do; nút Gỡ bài/Hủy bài, Góp ý);
  - Lịch đăng bài;
  - Content Gate.
  Có nút **Tạm dừng xuất bản**.
- **Cài đặt → Website**: địa chỉ và 3 khóa (đọc, gửi bản nháp, xuất bản). Khóa mã hóa, chỉ hiện 4 ký tự cuối; đổi địa chỉ hay khóa phải xác thực lại. Có nút "Kiểm tra kết nối".
- Hộp **Giao việc** có thêm loại việc "Viết FAQ/blog và đăng lên website".

### Kiểm chứng

| Bộ test | Đạt |
|---|---|
| `test_publishing.py`: Content Gate, khung giờ, IT-PUB-01…07, IT-LG-02, bắt buộc review của cấp trên, IT-PUB-01/02 với **website thật** | 12 |
| `test_api_publishing.py`: Cài đặt → Website (khóa không bao giờ trả về), lịch đăng, Content Gate, tạm dừng, audit | 2 |
| `web/tests/acceptance.php` (gồm AT-09') | 27 ca |

- Toàn bộ backend: **165 test đạt** khi có website thật. Không có website thật thì 164 đạt, 1 bỏ qua (CI luôn dựng website thật).
- ruff, ruff format, mypy strict đều sạch. Frontend: tsc, eslint, build đạt.
- **E2E đạt.** Luồng thêm, chạy với "website giả" `e2e/fake_site.py` (chỉ trong `e2e/`):
  1. nhập địa chỉ và 3 khóa; khóa không hiện lại trên trang; "Kiểm tra kết nối" thấy 1 sản phẩm;
  2. giao Nội dung viết FAQ có đăng;
  3. Giám đốc Marketing duyệt review;
  4. bài vào lịch 11:30 và hiện ở tab Sắp đăng;
  5. thử Content Gate với "chữa bệnh… cam kết 100%" → bị chặn;
  6. tạm dừng rồi cho chạy lại.
- RAM: không thêm dịch vụ. Worker `worker` chạy thêm vòng hàng chờ xuất bản; RSS đo lại khi rảnh vẫn khoảng 136 MB (giới hạn 384 MB).

### Lệch so với kế hoạch (ghi trung thực)

| Kế hoạch | Thực tế | Lý do |
|---|---|---|
| Từ điển Content Gate là `shared_knowledge` loại `policy` (SECURITY_PLAN §6.3) | Là cài đặt `content_gate`, chỉ Owner sửa, có audit | Từ điển là luật cứng, cần đọc nhanh, không cần truy hồi ngữ nghĩa. Đưa vào trí nhớ chung khi Learning Engine (Sprint 5) đề xuất thêm cụm |
| Đối chiếu giá, **thành phần, quy cách**, khuyến mãi với catalog | Đối chiếu **giá**. Khuyến mãi luôn cần Owner duyệt. Thành phần và quy cách chưa đối chiếu | Catalog của website chưa có trường thành phần có cấu trúc. Ghi vào việc của 4c/Sprint 5 |
| Bảng `publications`, `publication_queue`, `publish_schedule`, `telegram_actions` | Gộp thành `publish_queue`; lịch đăng là cài đặt; nút là `telegram_buttons` (+ `telegram_prompts`) | Một dòng đi suốt đời bài, ít bảng hơn. DATABASE_SCHEMA đã sửa |
| Lịch đăng ở *Cài đặt → Lịch đăng bài* | Ở trang **Xuất bản → Lịch đăng bài** | Đặt cạnh hàng chờ để thấy ngay hệ quả khi đổi lịch |
| Hạn mức ngày đếm ở bảng `publications` và ở website | Máy: hạn mức theo agent của Policy Engine (`site.publish`, đếm trong `tool_invocations`) cộng lịch đăng (mỗi khung một bài). Website đếm tổng (lớp 5) | Không cần bảng đếm riêng; website vẫn là chốt chặn cuối, máy lỗi cũng không vượt được |
| Mã chống trùng gửi website | `co:<id hàng chờ>` (bài đăng), `co:draft:<id>` (bài bị chặn) | Theo IMPLEMENTATION_PLAN: tiền tố `co:` để không trùng dịch vụ cũ |

### Phát hiện khi dựng CI cho website (ngoài phạm vi 4b, chưa sửa)

Lần chạy đầu, job nghiệm thu website dùng MariaDB 11 và trượt 2 ca cũ (không liên quan xuất bản):
- **AT-01** (hai khách mua cùng món còn 1): MariaDB từ 11.6 bật `innodb_snapshot_isolation`. Một trong hai đơn nhận lỗi CSDL 1020 thay vì báo "hết hàng" rõ ràng. Không bán vượt kho, nhưng khách thấy lỗi chung.
- **AT-11** (sao lưu/khôi phục): client MySQL 8 có sẵn trên máy CI không khôi phục được bản sao lưu của MariaDB.

CI giờ dùng MariaDB 10.11 (cùng máy dev) và client MariaDB cùng bản. Nếu hosting nâng lên MariaDB ≥ 11.6, cần sửa luồng đặt hàng của website: bắt lỗi 1020 rồi thử lại hoặc trả `OUT_OF_STOCK`. Đã ghi vào câu hỏi cho Owner (Q-W2).

## Phần 4c-1: CEO giao việc xuống Giám đốc rồi tới SEO và Nội dung, trên dữ liệu thật (29/11/2026)

Sau phần này, anh/chị giao một **mục tiêu** cho AI CEO, ví dụ "Tháng 12 có thêm khách tìm thấy cà phê phin giấy trên Google", rồi cả phòng tự làm:
1. AI CEO giao Giám đốc Marketing.
2. Giám đốc giao SEO chọn chủ đề và lập dàn ý; giao Nội dung viết bài **sau khi** SEO xong.
3. SEO đọc dữ liệu **thật** của website:
   - danh mục sản phẩm, giá, bài đã đăng;
   - câu khách hỏi trợ lý website mà chưa có câu trả lời.
   Chưa kết nối Search Console nên SEO không nêu số lượt tìm kiếm.
4. Nội dung nhận dàn ý của SEO làm đầu vào, đọc nhãn đầy đủ của sản phẩm rồi viết.
5. Giám đốc review từng bài (góp ý được, agent sửa theo).
6. Bài vào lịch đăng, qua đủ 5 lớp chặn của 4b.
7. Giám đốc báo CEO, CEO báo anh/chị (trên dashboard và Telegram), nói đúng tình trạng bài, ví dụ "đã xếp lịch đăng lúc 19:30 01/12".

### Đã xong (kèm bằng chứng)

**Mục tiêu của Owner**
- Hộp **Giao việc** có loại "Mục tiêu: AI CEO hoặc giám đốc tự chia việc xuống các phòng". Mục tiêu chỉ giao được cho CEO hoặc giám đốc (`TASK_GOAL_AGENT`). Tiêu chí mặc định: có báo cáo tóm tắt.
- Ô **"Cho phép đăng FAQ/blog lên website"** (mặc định bật) áp cho cả cây việc. Tắt thì bài chỉ được viết, không đăng.
- Mục tiêu xong: báo cáo của CEO gửi qua Telegram (loại "báo cáo", theo giờ yên lặng).

**Giao việc nối tiếp (`after`)** (`app/tasks/tools.py`, `bus.py`, `runtime.py`)
- Trong một kế hoạch, bước giao việc sau ghi `after: [1]` thì chờ việc ở bước 1. Runtime đổi số bước thành mã việc con một cách tất định, nên chạy lại từ checkpoint cho cùng kết quả.
- Chỉ chờ được việc anh em do chính việc đó giao (`DELEGATE_AFTER_INVALID` nếu trỏ sai).
- Việc sau nhận **kết quả của việc trước làm đầu vào** (nút `load`). Prompt ghi rõ nếu việc trước đã đọc dữ liệu bên ngoài chưa xác minh.
- Việc trước bị từ chối/hủy/lỗi hết lượt → việc sau bị hủy (`UPSTREAM_NOT_DONE`), không gọi model, không ghi trải nghiệm rỗng. Việc trước không tạo được (message lỗi hẳn) → việc sau cũng không tạo hoặc bị hủy. Cấp trên không chờ mãi.
- Danh sách việc hiện **"Chờ kết quả của SEO"**. Việc của agent đang tạm dừng hiện **"Agent đang tạm dừng: bấm Chạy lại ở trang Agent để làm tiếp"**.

**Luật đăng bài trong chuỗi giao việc (Q-A1)**
- FAQ/blog có `publish` thì người review **luôn** là Giám đốc Marketing, kể cả khi CEO giao thẳng cho chuyên viên. Không giao việc đăng bài cho chính Giám đốc (`DELEGATE_REVIEWER_SELF`).
- `site.publish` kiểm thêm: lượt review "duyệt" gần nhất phải của Giám đốc Marketing (hoặc Owner). Trước đây chỉ kiểm "có review đạt".

**Dữ liệu thật cho SEO và Nội dung** (`app/content/tools.py`)
- `site.catalog` trả **danh sách gọn** (tên, mô tả ngắn, từ khóa, giá từng quy cách, danh mục, bài đã đăng kèm sản phẩm), khoảng 4.700 ký tự cho 16 sản phẩm thật. Lọc theo `product_id` thì có **nhãn đầy đủ** (thành phần, cách dùng, bảo quản, dị ứng, `info_version`). Trước đây trả nhãn đầy đủ của mọi sản phẩm và bị cắt ở 3.000 ký tự giữa JSON, nên agent chỉ thấy một phần danh mục.
- `site.faq` chạy thật (trước đây `NOT_CONFIGURED`): FAQ đã đăng + câu khách hỏi chưa có câu trả lời (30 ngày, số lần hỏi). Đánh dấu dữ liệu bên ngoài, che SĐT/email thêm một lần. SEO và Nội dung đã có quyền công cụ này từ trước nên **không phải sửa bộ não**.
- Mỗi kết quả công cụ / việc con / việc trước đưa vào prompt tối đa 8.000 ký tự (trước: 3.000).
- Cấp trên nhận cả **tình trạng bài** của việc con (đã xếp lịch lúc nào, đã đăng, bị chặn, đã gỡ), nên báo cáo đúng sự thật, không đoán.

**Content Gate và tự kiểm tra**
- **Chống trùng bài:** tiêu đề gần trùng (giống hệt khi bỏ dấu, hoặc ≥ 80% từ chung) với bài đã đăng trên website hoặc bài đang chờ đăng → chặn, thành bản nháp. Lúc đến giờ đăng chỉ so với bài đã đăng, nên các bài cùng chờ không chặn lẫn nhau.
- Việc FAQ/blog tự có tiêu chí "nội dung ≥ 800 ký tự chữ" (FAQ ≥ 60), **đo giống Content Gate** (bỏ thẻ HTML). Bài ngắn bị bắt ở bước tự kiểm tra, agent viết lại, thay vì qua review rồi mới bị Content Gate chặn. Lỗi này lộ ra khi chạy E2E.

**Sửa lỗi cũ phát hiện khi chạy chuỗi (Sprint 2)**
- **Hạn mức ngày của Policy Engine đếm cả chính lời gọi đang xét.** Tool Gateway ghi lời gọi ("running") trước khi hỏi Policy Engine, nên hạn mức `per_day: 2` chỉ cho 1 lần. Hệ quả thật: Nội dung đăng 1 FAQ rồi bị chặn khi đăng blog cùng ngày. Đã sửa (`PolicyCtx.invocation_key`), có test hồi quy UT-POL-06b. Đã kiểm: bỏ phần sửa thì test này trượt.

### Kiểm chứng

| Bộ test | Đạt |
|---|---|
| `test_orchestration.py`: **IT-ORCH-02 (bản 4c-1) với website giả và website THẬT**, việc trước bị từ chối, `after` sai, luật đăng bài, review không phải Giám đốc, message lỗi không để việc treo (2 thứ tự), catalog gọn + câu hỏi đã che, chống trùng tiêu đề, tự kiểm tra đo như Content Gate | 11 |
| `test_policy.py`: UT-POL-06b hạn mức ngày không đếm chính lời gọi | 1 |

IT-ORCH-02 với **website thật** (PHP + MariaDB 10.11, dữ liệu seed 16 sản phẩm), đi hết chuỗi:
1. Một khách hỏi trợ lý website "Pha drip bag bằng máy pha có được không" và trợ lý chưa trả lời được.
2. Owner giao mục tiêu qua API.
3. SEO đọc catalog và câu hỏi đó, chọn "Cà phê phin giấy tiện lợi": sản phẩm khớp từ khóa "drip bag" và chưa có blog.
4. Nội dung chỉ bắt đầu sau khi SEO xong, đọc nhãn thật ("Treo phin giấy lên cốc, rót 120ml nước sôi làm 3 lần").
5. Giám đốc yêu cầu sửa "nhắc tên Xưởng Trà Mộc", agent sửa, vòng 2 duyệt; góp ý thành "Bài học" kèm kiểm tra.
6. Bài vào lịch đăng với `source_refs` đúng `info_version` thật.
7. Đến giờ: **bài lên website thật**, trang bài trả 200 và có nội dung nhãn; catalog website liệt kê bài.
8. Content Gate: giá đúng (theo website) → cần Owner duyệt; giá sai → chặn; viết lại đúng tiêu đề bài vừa đăng → chặn vì trùng.
9. Owner gỡ bài trên website thật → "Bài học: bài bị gỡ" trong trí nhớ riêng của Nội dung. Bốn agent đều có trải nghiệm trong trí nhớ **riêng**. Báo cáo mục tiêu nằm trong hàng gửi Telegram.

- Toàn bộ backend: **177 test đạt** khi có website thật. Không có website thật thì 175 đạt, 2 bỏ qua (CI luôn dựng website thật). ruff, ruff format, mypy strict đều sạch. Frontend: tsc, eslint, build đạt.
- **E2E đạt**, thêm bước 8m–8o:
  1. Owner giao mục tiêu cho AI CEO trên dashboard (ô "Cho phép đăng" đã bật sẵn).
  2. SEO đang tạm dừng (từ bước 3), nên việc của Giám đốc hiện "SEO: Agent đang tạm dừng…" và "Nội dung: Chờ kết quả của SEO".
  3. Owner bấm Chạy lại SEO, chuỗi chạy tiếp.
  4. Mục tiêu "Xong", kết quả có tên bài và "đã xếp lịch đăng lúc …"; trang Xuất bản có bài "Chờ giờ đăng".
- RAM: không thêm dịch vụ, không thêm thư viện.

### Lệch so với kế hoạch (ghi trung thực)

| Kế hoạch | Thực tế | Lý do |
|---|---|---|
| IT-ORCH-02 theo SRS §6.2: SEO → Content → **Creative → CRO** → SEO → Director → **bản nháp** | SEO → Nội dung → Giám đốc review → **tự xuất bản** (ADR-16) | Creative cần công cụ tạo ảnh (Q-I6), CRO cần GA4: chưa có thì chỉ chạy được ở chế độ giới hạn. Owner đã chọn tự xuất bản (Q-A1), nên chuỗi đi tới bài đăng thật thay vì bản nháp. Creative/CRO nối vào bằng chính cơ chế `after` khi có công cụ |
| "Đồ thị tổ chức" LangGraph riêng cho quy trình liên agent (ADR-05) | Cây task + phụ thuộc `after`; mỗi task chạy đồ thị nhận thức | Một nguồn sự thật, khởi động lại vẫn chạy tiếp như mọi task, không phải đối soát thêm một đồ thị. ARCHITECTURE đã ghi |
| `feedback → experience_record` qua `/api/sync/feedback` | Phản hồi đi qua hàng chờ xuất bản (gỡ bài, góp ý của Owner → bài học) | Đường này đã có từ 4b, chạy ngay khi Owner bấm. Đọc `/api/sync/feedback` để học từ duyệt của nhân viên làm ở Sprint 5 (Learning Engine) |
| SEO dùng số liệu tìm kiếm | Dùng câu khách hỏi + danh mục + bài đã đăng | Chưa kết nối GSC (Sprint 8). Luật cứng "không bịa số liệu tìm kiếm" giữ nguyên; prompt ghi `gsc.read` "chưa kết nối" |

### Phát hiện (ngoài phạm vi 4c-1, chưa sửa)

- Trợ lý chat của website trả lời nhầm câu FAQ cho câu hỏi khác. Ví dụ "Cà phê phin giấy dùng với máy pha được không?" nhận câu trả lời của FAQ "Cà phê có tẩm ướp hương liệu không?". Câu đó vì vậy cũng không vào danh sách "chưa có câu trả lời" cho SEO. Đã ghi câu hỏi cho Owner (Q-W3).

## Phần 4c-2: chấm điểm độc lập, giải quyết bất đồng, giọng văn thương hiệu, AC-BRAIN-01 (29/11/2026)

Sau phần này:
- mỗi việc agent làm xong được **chấm điểm độc lập** (agent không tự chấm). Anh/chị xem điểm của từng agent ở tab **Đánh giá**, luôn kèm số mẫu và khoảng tin cậy;
- khi hai agent đưa ý kiến khác nhau, hệ thống chọn theo **bằng chứng kiểm chứng được**; không rõ thì Giám đốc quyết, rồi tới AI CEO, rồi tới anh/chị;
- **giọng văn thương hiệu** do Claude soạn nằm ở trang **Phê duyệt**. Anh/chị đọc toàn văn và duyệt một lần, từ đó mọi agent viết theo và bị chấm theo nó;
- đã chứng minh agent **học từ góp ý của anh/chị qua khởi động lại** (AC-BRAIN-01) cho SEO và Nội dung.

### Đã xong (kèm bằng chứng)

**Evaluation Service bản đầu** (`app/evaluation/`, migration `0007_evaluation`)
- Việc kết thúc (trừ việc review) có một `experience_records`, mở trong cùng giao dịch với lúc việc xong. Không tính vào KPI của agent: việc chưa làm ra gì (bị hủy theo việc cha, lỗi hạ tầng).
- Worker chấm mỗi 15 giây, theo 4 tầng (BRAIN_SPEC §8), mỗi tầng một dòng `evaluation_results`:
  1. **Tất định** (`rules.yaml` có phiên bản):
     - *cổng chặn*: tiêu chí thành công của việc + lỗi chặn của Content Gate. Trượt cổng thì điểm cả việc **= 0**;
     - *mục mềm* theo loại việc: độ dài tiêu đề/meta/thân bài, có tiêu đề phụ, không dùng từ giọng văn đã cấm, bằng chứng kiểm chứng được, không nêu số lượt tìm kiếm khi chưa đọc Search Console.
  2. **Người**: anh/chị duyệt ngay = 1; sửa rồi duyệt hoặc góp ý bài đã đăng = 0,6; từ chối hoặc gỡ bài = 0. Review của agent cấp trên **không** tính là phản hồi người (chỉ ghi để xem).
  3. **Kinh doanh** (GSC, đơn hàng gắn nguồn): chưa có, tầng vắng mặt và trọng số chia lại. Sprint 8.
  4. **Giám khảo AI khác họ**: bài do Claude viết thì model OpenAI chấm, và ngược lại. Hồ sơ dự phòng rơi về cùng họ thì kết quả bỏ. Trọng số **0** cho tới khi khớp với anh/chị (≥ 50 mẫu, kappa ≥ 0,6), sau đó 15%.
- "Bằng chứng kiểm chứng được" nghĩa là:
  - `tool:<công cụ>` mà **chính việc đó** đã chạy thành công;
  - hoặc `memory_id` mà việc đó đã truy hồi (theo `memory_access_log`);
  - URL tính nửa điểm; câu tự khai không tính.
- Phản hồi đến muộn (gỡ bài, góp ý trên Telegram) → chấm lại việc đó. Đầu ra không đổi thì không gọi giám khảo lần nữa.
- API `GET /agents/{key}/evaluation`: điểm trung bình + khoảng tin cậy 95%, tỉ lệ duyệt nguyên văn + khoảng Wilson, độ khớp giám khảo, 20 việc gần nhất. Trang một việc có ô **Đánh giá độc lập** (từng tầng, từng mục đạt/chưa đạt).

**Giải quyết bất đồng** (`app/tasks/collab.py`, IT-A2A-03)
- Cấp trên **hỏi ý kiến** bằng `task.delegate` có `consult: "<câu hỏi>"`. Mỗi agent nộp một phương án (`proposal`: option, rationale, evidence). Việc này không qua review. Không cần sửa bộ não vì dùng quyền `task.delegate` sẵn có.
- Các phương án về đủ (nút `resolve` của đồ thị):
  - giống nhau → đồng thuận;
  - khác nhau → Evaluation chấm từng phương án (rubric `proposal` + tỉ lệ bằng chứng kiểm chứng được), chênh ≥ 0,2 thì tự chọn;
  - không rõ → người hỏi phải ghi `decisions` trong kết quả. Thiếu thì tự kiểm tra bắt và **soạn lại** (không giao việc lại).
- Leo thang (nút `decide`):
  - Giám đốc đặt `escalate` → AI CEO nhận một việc `decision`, Giám đốc chờ rồi soạn lại theo quyết định của CEO;
  - CEO đặt `escalate` → anh/chị duyệt trên Phê duyệt/Telegram. Duyệt = đồng ý đề nghị; Từ chối = không chọn phương án nào.
- Quyết định, lý do và ai quyết ghi vào `collaboration_sessions` và vào **trí nhớ trải nghiệm riêng của mọi bên** (người đề xuất, người quyết, người hỏi).
- Sửa kèm: việc đã có kết quả việc con mà tự kiểm tra trượt thì **soạn lại**, không quay về lập kế hoạch. Trước đây có thể giao việc con lần nữa.

**Giọng văn thương hiệu** (Q-O3; `brains/_shared/brand_voice.yaml`, `app/knowledge/brand.py`)
- Claude soạn bản 1.0.0 dựa trên giọng website hiện có (FAQ xưng "bạn", mô tả ngắn, nói thẳng), tính cách agent Nội dung và luật Content Gate. Gồm:
  - tính cách, xưng hô, nhịp câu;
  - nên / không nên;
  - 16 cụm từ không dùng, cách thay thế;
  - quy ước theo kênh (FAQ, blog, Facebook, Zalo);
  - 3 ví dụ trước/sau.
- Lệnh `sync-brains` lúc khởi động (và nút "Đọc lại thư mục bộ não") đưa bản này vào hàng chờ duyệt (hạn 14 ngày). Trang Phê duyệt hiện **toàn văn**, Telegram có nút Duyệt/Từ chối. Bản đã duyệt không bị hỏi lại; sửa tệp và tăng `version` thì hỏi lại.
- Duyệt xong:
  - cài đặt `brand_voice`;
  - kiến thức chung (company, `category: brand`, thay bản cũ).
- Từ đó phòng Marketing, phòng Kinh doanh và mọi việc FAQ/blog có phần giọng văn trong prompt. Evaluation trừ điểm khi dùng từ đã cấm. Chưa duyệt thì không áp dụng.

**AC-BRAIN-01 cho SEO và Nội dung** (`tests/test_ac_brain.py`, bản model giả)
- Owner review giờ ghi được **kiểm tra tự động cho những lần sau** (ô "Phải có / Không được có … ở phần …" trong khung review). Góp ý kèm từ chối cũng thành bài học có kiểm tra (trước đây chỉ góp ý "yêu cầu sửa").
- Kết quả từng bước ghi ở `docs/KET-QUA-NGHIEM-THU-AI-COMPANY.md`.

**IT-ORCH-01 "Tìm khách sỉ"** (`test_orchestration.py`)
- Chuỗi:
  1. Owner giao mục tiêu (cần duyệt).
  2. AI CEO giao Data Analyst lập tiêu chí, rồi giao Giám đốc Kinh doanh (`after`).
  3. Giám đốc Kinh doanh giao Sales Intelligence tìm trên web.
  4. Review từng cấp.
  5. CEO báo cáo và **chờ anh/chị duyệt trước khi liên hệ**.
- Data Analyst gọi `site.aggregates`, nhận `NOT_CONFIGURED` và ghi rõ là thiếu dữ liệu, không bịa số.
- Tiêu chí mới `items_have` (vd mỗi khách sỉ phải có `source_url`): dòng thiếu nguồn bị bắt trước khi nộp.
- Tìm kiếm web chưa có tích hợp: test thay bằng kết quả cố định, chỉ trong `tests/`.

**Content Gate đối chiếu nhãn website**
- % thành phần nêu trong bài phải đúng nhãn, vd "gừng sẻ 80%" trong khi nhãn ghi 70% → chặn.
- Quy cách "hộp/túi/hũ + số + đơn vị" phải là quy cách đang bán, vd "hộp 30 túi" trong khi website chỉ có hộp 20 túi → chặn.
- Website chưa ghi quy cách thì không đối chiếu được, nên không chặn.

**Sửa lỗi cũ phát hiện khi làm phần này**
- Bấm **Duyệt trên Telegram** cho việc đang chờ duyệt: tiến trình Telegram chưa nạp phần nối phê duyệt với việc, nên việc không được đánh thức. Đã nạp. Thêm lưới an toàn: job đối soát 5 phút đánh thức việc `WAITING_APPROVAL` mà yêu cầu duyệt đã có kết quả.
- Trang Phê duyệt hiện "task_output" thô cho loại "Kết quả việc": đã có nhãn tiếng Việt.

### Kiểm chứng

| Bộ test | Đạt |
|---|---|
| `test_evaluation.py`: UT-EVAL-01…05, giám khảo khác họ, giọng văn (soạn → duyệt → áp dụng đúng phòng), lưới an toàn đánh thức | 8 |
| `test_ac_brain.py`: AC-BRAIN-01 cho `content_agent` và `seo_agent` | 2 |
| `test_collab.py`: IT-A2A-03 (Evaluation chọn; Giám đốc quyết; leo thang CEO; leo thang Owner) | 4 |
| `test_orchestration.py`: IT-ORCH-01, đối chiếu nhãn | 2 |

- Toàn bộ backend: **193 test đạt** khi có website thật (không có website thật: 191 đạt, 2 bỏ qua). ruff, ruff format, mypy strict đều sạch. Frontend: tsc, eslint, build đạt. Migration `0007` lên/xuống/lên đạt.
- **E2E đạt**, thêm các bước:
  1. Phê duyệt có 2 việc chờ: thí nghiệm A/B và giọng văn thương hiệu (toàn văn hiển thị).
  2. Owner duyệt giọng văn trước khi giao mục tiêu.
  3. Mục tiêu xong → tab **Đánh giá** của Nội dung có điểm của bài blog vừa viết.
- RAM: không thêm dịch vụ. Worker chạy thêm vòng chấm điểm mỗi 15 giây; không có việc chờ chấm thì không gọi model.

### Lệch so với kế hoạch (ghi trung thực)

| Kế hoạch | Thực tế | Lý do |
|---|---|---|
| `evaluation_rules.yaml` riêng từng agent | Một `app/evaluation/rules.yaml` theo **loại việc**, có phiên bản | KPI trong `evaluation/performance.yaml` của từng agent được tính từ các bản ghi này. Rubric theo loại việc dùng chung cho mọi agent làm cùng loại việc |
| Giọng văn thương hiệu là `shared_knowledge` loại `policy` (DECISIONS Q-O3) | Kiến thức chung `category: brand` + cài đặt `brand_voice` | Cài đặt cho prompt và rubric đọc nhanh, không cần truy hồi. Kiến thức chung để agent truy hồi được |
| AC-BRAIN-01 bản model thật chạy hằng đêm | Chưa có | Cần khóa API thật của Owner. Sẽ làm khi Owner chạy thử 1 tuần |
| IT-ORCH-01: Giám đốc Kinh doanh giao cả SI và DA | CEO giao DA, rồi giao Giám đốc Kinh doanh sau đó (`after`); Giám đốc Kinh doanh giao SI | DA thuộc phòng Công nghệ & Dữ liệu; Giám đốc Kinh doanh không được giao khác phòng (AGENT_DESIGN §5) |
| Bảng `agent_conversations` (Sprint 4c) | Chưa tạo | Dùng cho chat agent / chat công ty ở Control Center (Sprint 8). Chưa có màn hình nào cần |

## Tổng kết Sprint 4

| Tiêu chí thoát (IMPLEMENTATION_PLAN §3) | Kết quả |
|---|---|
| IT-ORCH-01/02 | đạt (IT-ORCH-02 trên website thật) |
| IT-REC-*, IT-LG-*, IT-A2A-01…04 | đạt |
| IT-PUB-01…07, WEB-AT-09' | đạt |
| AC-BRAIN-01 cho SEO và Nội dung | đạt (bản model giả, trong CI) |
| Số liệu chi phí thật cho 1 tuần chạy thử | **chưa có**: cần anh/chị chạy trên máy với khóa API thật |

Đếm theo đồ thị, một mục tiêu như ở 4c-1 cần khoảng 14–16 lời gọi model:
- CEO 3 (lập kế hoạch, review Giám đốc, báo cáo);
- Giám đốc 4 (lập kế hoạch, review SEO, review bài, tổng hợp);
- SEO 2;
- Nội dung 2–4 (thêm 2 nếu phải sửa một vòng);
- Content Gate 1;
- giám khảo 2 (dàn ý SEO và bài blog).

Với hồ sơ model hiện tại (Sonnet viết, GPT mini chấm), con số này chỉ là ước lượng. Cần đo bằng một tuần chạy thật.

### Việc chuyển sang sau Sprint 4

- Số liệu chi phí 1 tuần: anh/chị chạy trên máy với khóa API thật. Tab Đánh giá và Cài đặt → Ngân sách hiện số liệu.
- AC-BRAIN-01 bản model thật (eval hằng đêm có ngân sách): làm cùng lúc chạy thử.
- Giờ vàng riêng của xưởng: Data Analyst tính lại sau 4 tuần chạy thật (ADR-16).
- Đọc `/api/sync/feedback` (nhân viên duyệt/sửa bản nháp trên website) làm tín hiệu người cho Evaluation: Sprint 5 (Learning Engine).
- Tầng kinh doanh của Evaluation (GSC, GA4): Sprint 8.
- Q-W3 (trợ lý chat website trả lời nhầm FAQ): chờ anh/chị quyết, sửa trong PR riêng của `web/`.
