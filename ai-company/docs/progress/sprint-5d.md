# Báo cáo Sprint 5d: Văn phòng 3D, giao ban hằng ngày, đồng bộ tự động (03/12/2026)

Yêu cầu của Owner (DECISIONS lần 6): *văn phòng AI tự đồng bộ dữ liệu, Owner chỉ thao tác trên trang quản trị; có màn hình xem văn phòng hoạt động, mỗi agent là một nhân vật hoạt hình 3D, các phòng ban tách biệt, nhân vật đi lại trao đổi, tụ họp cà phê, có phòng họp giao ban 15 phút mỗi ngày.*

## Đã có

**Màn hình Văn phòng 3D** (`/van-phong`, mục **Văn phòng 3D** ở thanh bên; three.js, `components/office3d/`)
- 5 phòng ban tách biệt (Điều hành, Marketing, Kinh doanh, Tăng trưởng, Công nghệ & Dữ liệu) + **Phòng họp** + **Góc cà phê**, nối bằng hành lang có cửa. Mỗi agent một nhân vật hoạt hình 3D, màu theo phòng ban, có bàn riêng.
- Nhân vật **đi bộ theo đường thật** (ra cửa, hành lang, vào cửa phòng kia). Có việc đang chạy thì ngồi bàn (màn hình sáng, nhãn hiện bước đồ thị); chờ duyệt thì ngồi chờ; rảnh thì ra góc cà phê; Owner tạm dừng/tắt thì vắng.
- **Trao đổi công việc**: khi có tin nhắn thật giữa hai agent (Message Bus) trong 90 giây gần nhất, người gửi đi tới bàn người nhận, nói loại tin + tên việc, người nhận đáp "Đã nhận việc", rồi quay về. Mở trang không phát lại chuyện cũ.
- **Góc cà phê**: người rảnh tụ quanh bàn cao/sofa, lần lượt kể việc **thật** vừa xong.
- **Phòng họp**: đúng giờ giao ban, người dự họp vào ngồi quanh bàn; màn hình đếm ngược; lần lượt từng người báo cáo số liệu thật của biên bản.
- Bấm nhân vật để xem chi tiết; nút zoom vào phòng họp / góc cà phê; tôn trọng `prefers-reduced-motion`. Không có hoạt động nào bịa: mọi bong bóng nói lấy từ dữ liệu thật.

**Họp giao ban hằng ngày** (`app/office/standup.py`, migration `0011_office`)
- Mặc định 8:30 giờ VN, 15 phút; Owner đổi giờ, thời lượng, ngày họp ở **Cài đặt → Văn phòng**.
- Biên bản tổng hợp tất định từ `tasks` và `model_usage` (đã xong / đang làm / vướng / chi phí mỗi agent). **Không gọi model, không tốn ngân sách.**
- Mỗi ngày một biên bản (chống trùng). Máy tắt lúc họp thì họp bù trong 2 giờ, quá hạn ghi `skipped` kèm lý do. Giao ban không chặn việc đang chạy.

**Đồng bộ dữ liệu website tự động có sổ** (`app/office/sync.py`)
- Nhãn sản phẩm và kết quả duyệt bản nháp tự đồng bộ mỗi giờ; mỗi lượt là một dòng `sync_runs` (lúc nào, được bao nhiêu, lỗi gì). Lịch tính từ CSDL nên tắt máy bật lại vẫn đúng nhịp.
- Nút **Đồng bộ ngay** trên Tổng quan (có audit, bấm nhiều lần không chạy trùng); lượt kẹt do worker chết được đóng `STALE`; website chưa kết nối thì trả `not_configured`.

**API** `/api/v1`: `office/scene`, `office/standups` (GET/POST), `office/settings` (GET/PUT), `sync` (GET), `sync/{kind}/run` (POST).

## Kiểm thử (03/12/2026, Postgres 16 + Redis cục bộ)

| Nội dung | Kết quả |
|---|---|
| `tests/test_office.py` (10 ca: biên bản là số liệu thật, họp bù/bỏ lỡ, cài đặt ngày họp, khung giờ kế tiếp, cảnh phản ánh trạng thái thật, phòng họp trong giờ giao ban, đồng bộ theo lịch có sổ, bấm đồng bộ chống trùng + audit, website sập/chưa cấu hình, lượt kẹt) | đạt |
| Toàn bộ backend `pytest` | đạt (2 ca bỏ qua sẵn có) |
| Frontend `typecheck`, `lint`, `build` | đạt |

## Chưa làm / ghi rõ để Owner biết

- **Chưa kiểm bằng mắt trên trình duyệt thật**: môi trường làm việc không có GPU/WebGL. Logic cảnh và dữ liệu đã có test; Owner cần mở `/van-phong` trên máy Windows để chấm hình dạng, tốc độ khung hình trên RX 560, và báo lại để chỉnh.
- Nhân vật là hình khối đơn giản dựng bằng mã (không có mô hình tải ngoài), nên nhẹ cho RX 560.
- "Tự động xây web": văn phòng tự đồng bộ dữ liệu, soạn FAQ/blog và tự xuất bản qua 5 lớp chặn (Sprint 4). **Không** có công cụ sửa giá, kho, đơn, khuyến mãi hay mã nguồn website; việc đó vẫn do Owner làm (CLAUDE.md, ranh giới với website). Nếu "build web" nghĩa rộng hơn (ví dụ AI đề xuất trang landing mới), cần Owner xác nhận để làm ở Sprint 6–8.
