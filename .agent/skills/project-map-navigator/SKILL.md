---
name: project-map-navigator
description: Điều hướng mã nguồn HanFlow (ting-chinese) qua PROJECT_MAP.md để tiết kiệm token và giữ bản đồ đồng bộ.
---

# Project Map Navigator

## Quy tắc bắt buộc

1. **Đọc bản đồ gốc trước:**
   - Trước mọi tác vụ đọc/sửa code, đọc `PROJECT_MAP.md` ở thư mục gốc (`D:\Project\ting-chinese\PROJECT_MAP.md`) để xác định chính xác vùng/hàm/selector cần chạm tới.
2. **Cấm quét mù:**
   - Không dùng `list_dir` / `Get-ChildItem` lặp đi lặp lại; chỉ đọc đúng dải dòng liên quan.
3. **Single-Pass Edit (Bắt buộc):**
   - Đọc trọn phần cần sửa trong 1 lần duy nhất và gộp toàn bộ thay đổi trên cùng một tệp vào ít lượt sửa nhất có thể.
4. **Sync-on-Write:**
   - Cập nhật lại `PROJECT_MAP.md` (giữ `<= 120` dòng) ngay khi thêm/sửa hàm hoặc selector cốt lõi.
