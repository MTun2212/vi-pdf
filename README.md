# Vi PDF v2.4.0 — Đọc, Sửa PDF Giữ Nguyên Font, OCR Tiếng Việt Offline & AI

Phần mềm desktop **miễn phí, mã nguồn mở (GNU AGPL-3.0), không watermark, không telemetry** chạy trực tiếp trên Windows 10/11 với giao diện tối giản song ngữ **Việt – Anh (`VI / EN`)**.

## Các tính năng nổi bật (v2.4.0)

1. **Chỉnh sửa PDF giữ nguyên font gốc (4 tầng) & chuẩn hóa hình học hoàn hảo**:
   - Tái sử dụng font nhúng trong PDF (kiểm tra glyph rỗng qua `fontTools`) hoặc khớp font Windows đủ dấu tiếng Việt; giữ nguyên cỡ chữ, đậm/nghiêng, màu sắc, góc xoay và đường chân chữ.
   - Hỗ trợ hoàn chỉnh các file PDF bị **xoay trang (`90°/180°/270°`)**, **lệch gốc `CropBox`**, **khổ siêu nhỏ (`72–250 pt`, zoom tới 1000%)** và **khổ siêu lớn (`> 2500 pt`)**.
2. **Giải mã tự động font tiếng Việt đời cũ (VNI-Windows, Mac-VNI `AVn*`, TCVN3 / ABC & font ẩn tên `TTE*`)**:
   - Tự động chuyển mã sang Unicode chuẩn khi đọc, tìm kiếm (`Ctrl+F`), sao chép (`Ctrl+C`), sửa trực tiếp, hỏi AI và xuất Word — kể cả các đầu sách dàn trang InDesign/Mac dùng bộ font `AVnPalatino2`, `AVnGiovanni`, `AVnGeorgia`, `VNI-Helve`, `.VnTime` hoặc font bị đổi tên ngẫu nhiên.
3. **Siêu tốc trên sách khổng lồ (300 MB / 1.300+ trang) & Cứu hộ PDF bị hỏng**:
   - **Page-Level Delta Undo** & xả đĩa tạm thông minh: sửa trang trên file 300 MB chỉ tốn vài MB RAM & vài chục mili-giây (giảm ~100× RAM).
   - **Tìm kiếm siêu tốc (~500× nhanh hơn)** trên tài liệu > 1.000 trang bằng lọc nhanh không giải nén ảnh nền.
   - **Tự động cứu hộ PDF bị hỏng header 0 trang**: tự tái tạo cây trang từ các đối tượng `/Type /Page` còn nguyên vẹn để mở đọc, OCR và lưu lại bản sạch.
4. **Bộ công cụ xoay trang & Tự xoay thẳng Offline**:
   - Xoay trái/phải 90° (`Ctrl+Shift+L` / `Ctrl+Shift+R`), xoay 180°, **Xoay nhiều trang hàng loạt**, và **Tự xoay thẳng trang bị scan ngang/ngược** (tích hợp sẵn cả trên thanh công cụ lẫn trước khi chạy OCR).
5. **OCR Tiếng Việt Offline chuyên sâu & Xuất Word / Excel chuẩn cột**:
   - **RapidOCR PP-OCRv6 + VietOCR W8 ONNX (233 ký tự có dấu)** chạy 100% cục bộ trên CPU (kiểm tra SHA-256).
   - Tự động đọc đúng thứ tự **sách trang đôi (Trái → Phải)**, nắn phối cảnh 4 điểm, cân bằng sáng giấy ố/bóng gáy, lọc mảnh rìa, khử dấu đỏ, nhận diện OCR cũ hỏng và trích xuất bảng scan nhiều cột sang Excel (`.xlsx`/`.csv`) & Word (`.docx`/`.doc`).
6. **Bộ công cụ văn phòng đầy đủ & Trợ lý AI nâng cao (Tùy chọn)**:
   - Bôi đen copy ở chế độ Đọc (`Ctrl+C`), In (`Ctrl+P`), Ghép/Tách PDF, Cắt trang đôi thành 2 trang đơn, Chèn ảnh & Chữ ký PNG trong suốt, Kiểm tra cập nhật thủ công.
   - Trợ lý AI đa nguồn: Google Gemini (Interactions API), OpenAI-Compatible hoặc **Ollama Offline 100%** (API Key mã hóa cục bộ bằng Windows DPAPI) — hỏi đáp kèm trích dẫn nhảy trang `[Trang X]`, tóm tắt, rà soát rủi ro và AI sửa nhanh giữ nguyên font gốc.

## Phát hành & Đóng gói
- **Gói Portable chia sẻ ngay**: `release\Vi_PDF_v2.4.0_Windows_x64.zip` (chạy trực tiếp `Vi_PDF.exe`, không cần cài Python).
- **Bộ cài đặt Windows Installer**: Biên dịch `installer\Vi_PDF_Setup.iss` bằng Inno Setup 6.
- **Microsoft Store MSIX (Ký số miễn phí)**: Đóng gói từ `store_msix\` bằng `store_msix\Build_MSIX_Store.ps1` (xem `STORE_SUBMISSION_CHECKLIST.md`).
- **Trang giới thiệu & Privacy URL (GitHub Pages)**: Thư mục `docs/` (`index.html` & `privacy.html`).
- **Kế hoạch Smoke Test 7 ngày**: Xem `SMOKE_TEST_PLAYBOOK.md`.

## Giấy phép
Phát hành dưới giấy phép **GNU AGPL-3.0** (xem tệp [LICENSE](LICENSE) và [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt)).
