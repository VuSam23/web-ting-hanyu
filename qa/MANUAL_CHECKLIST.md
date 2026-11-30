# Danh sách kiểm tra thủ công với YouTube thật (Đợt 1)

Thực hiện trên trình duyệt Chrome/Edge sau khi mở `index.html` (qua Live Server `http://127.0.0.1:5500` hoặc GitHub Pages):

## 1. Trình phát YouTube & Bộ điều khiển duy nhất (`controls=0`)
- [ ] Mở một bài học YouTube bất kỳ trong **Studio Học Tiếng Trung Qua Video**.
- [ ] Xác nhận khung video YouTube không còn ô trắng trống ở góc trên phải.
- [ ] Xác nhận thanh điều khiển mặc định của YouTube đã ẩn (`controls=0`), chỉ dùng bộ điều khiển của ứng dụng.
- [ ] Bấm nút **Phát** của app (hoặc nhấn phím `Space`): video phát bình thường.
- [ ] Kéo thanh tua (timeline scrubber) của app hoặc nhấn `←` / `→`: video nhảy đúng mốc thời gian.

## 2. Đồng bộ phụ đề & Thời lượng thật
- [ ] Quan sát tổng thời lượng bên phải thanh tua tự cập nhật đúng theo `player.getDuration()` của video YouTube thật (không bị kẹt ở `02:29` hay thời lượng giả).
- [ ] Khi phát qua các mốc `0s`, `2s`, `6s`, `11s`, `15s`: đối chiếu câu được tô sáng (**Đang phát** - viền xanh lá) với tiếng nói trong video, sai số **<= 0.3s**.
- [ ] Thử bấm **Đồng bộ Sub: `-0.5s` / `0.0s` / `+0.5s`**: kiểm tra phụ đề dịch chuyển khớp theo độ lệch và giữ nguyên sau khi tải lại trang (`F5`).
- [ ] Bấm chọn một câu khác trong danh sách khi video đang chạy: xác nhận câu **Đang chọn** (viền xanh dương) và câu **Đang phát** (viền xanh lá) hiển thị tách biệt rõ ràng.

## 3. Phòng thí nghiệm nhập bài (Wizard 3 bước) & Xuất JSON Tingflow
- [ ] Mở **Thêm Video & Tự động tạo Script**, xác nhận cảnh báo phụ đề cháy sẵn hiển thị ở Bước 1.
- [ ] Chọn **Giai đoạn luyện nghe (1–4)** và **Tốc độ đề xuất (`recommended_speed`)** theo ý muốn.
- [ ] Sang Bước 3 (**Dịch, duyệt & lưu**): kiểm tra không còn khối *"Đồng hồ xem trước"*, nút AI tạo Pinyin/dịch nằm ngay trên danh sách câu.
- [ ] Kiểm tra câu sửa nội dung tự gỡ trạng thái **Nghi sai**, bấm **Đã duyệt** chuyển sang xanh lá.
- [ ] Bấm **Tải về .JSON (Tingflow)** và kiểm tra file tải về có `id` dạng `lab-...` và `audio_xray: []`.
