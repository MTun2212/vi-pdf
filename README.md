<div align="center">

<img src="docs/vi_pdf_icon.png" alt="Vi PDF Logo" width="92" height="92" />

# Vi PDF

**Phần mềm đọc & chỉnh sửa PDF miễn phí giữ nguyên font gốc, OCR Tiếng Việt Offline chuyên sách scan & Trợ lý AI tùy chọn.**  
*Minimalist, 100% free & open-source Windows PDF reader, 4-tier font-preserving editor, offline CPU Vietnamese OCR & optional private AI assistant.*

[![Release](https://img.shields.io/github/v/release/MTun2212/vi-pdf?style=flat-square&color=2563eb&label=Release)](https://github.com/MTun2212/vi-pdf/releases/latest)
[![Windows CI](https://img.shields.io/github/actions/workflow/status/MTun2212/vi-pdf/ci.yml?style=flat-square&label=Windows%20CI)](https://github.com/MTun2212/vi-pdf/actions)
[![Downloads](https://img.shields.io/github/downloads/MTun2212/vi-pdf/total?style=flat-square&color=059669&label=Downloads)](https://github.com/MTun2212/vi-pdf/releases)
[![License: AGPL v3](https://img.shields.io/badge/License-AGPL--3.0-blue.svg?style=flat-square)](LICENSE)
[![Platform](https://img.shields.io/badge/Windows-10%20%2F%2011%20x64-0078D6?style=flat-square&logo=windows)](https://mtun2212.github.io/vi-pdf/)
[![Zero Telemetry](https://img.shields.io/badge/Telemetry-Zero-10b981?style=flat-square)](PRIVACY_POLICY.md)

**[Trang chủ / Landing Page](https://mtun2212.github.io/vi-pdf/)** • **[Tải bản v2.4.0 (Releases)](https://github.com/MTun2212/vi-pdf/releases/latest)** • **[Microsoft Store](https://apps.microsoft.com/detail/9N16QKTGQFTT)** • **[Chính sách quyền riêng tư](https://mtun2212.github.io/vi-pdf/privacy.html)**

</div>

---

## Tải về / Download (Windows 10 / 11 x64 — 100% Free, Zero Watermark)

| Gói cài đặt / Package | Phù hợp cho / Best for | OCR Tiếng Việt Offline | Liên kết / Link |
|---|---|---|---|
| **Windows Installer (`Setup_x64.exe`)** *(Khuyên dùng)* | Cài chuẩn Windows không cần Admin, tự tạo shortcut & *"Mở bằng Vi PDF"* | **Nhúng sẵn 100% Offline** (~42 MB) | [**Tải `Vi_PDF_v2.4.0_Setup_x64.exe`**](https://github.com/MTun2212/vi-pdf/releases/latest/download/Vi_PDF_v2.4.0_Setup_x64.exe) |
| **Portable ZIP (`Windows_x64.zip`)** | Giải nén chạy ngay `Vi_PDF.exe`, mang đi USB, không cần cài đặt | Tự tải 1 lần (SHA-256) khi bấm OCR | [**Tải `Vi_PDF_v2.4.0_Windows_x64.zip`**](https://github.com/MTun2212/vi-pdf/releases/latest/download/Vi_PDF_v2.4.0_Windows_x64.zip) |
| **Microsoft Store (MSIX)** | Ký số chính thức bởi Microsoft, cài 1 chạm & tự động cập nhật | **Nhúng sẵn 100% Offline** (~42 MB) | [**Microsoft Store (`9N16QKTGQFTT`)**](https://apps.microsoft.com/detail/9N16QKTGQFTT) |

> **Kiểm định an toàn:** Đã kiểm chứng thực chiến trên **386 file PDF / 75.233 trang** (tới 314 MB / 1.315 trang), **70/70 automated tests PASSED**, Windows Defender **0 mối đe dọa**, kèm mã kiểm tra toàn vẹn [`SHA256SUMS.txt`](https://github.com/MTun2212/vi-pdf/releases/latest/download/SHA256SUMS.txt).

---

## Ảnh giao diện thực tế / Screenshots

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/01_vipdf_light_vi_font_edit.png" alt="Sửa PDF giữ nguyên font gốc (Light VI)" />
      <br /><sub><b>Sửa chữ PDF giữ nguyên font gốc 4 tầng</b> (Chế độ Sáng • Tiếng Việt)</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/03_vipdf_dark_vi_scanned_book.png" alt="OCR sách scan trang đôi & sửa trực tiếp (Dark VI)" />
      <br /><sub><b>OCR Tiếng Việt Offline & sửa trực tiếp trên ảnh scan</b> (Chế độ Tối)</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img src="docs/screenshots/02_vipdf_light_en_ai_panel.png" alt="Trợ lý AI tùy chọn & giao diện tiếng Anh (Light EN)" />
      <br /><sub><b>Optional AI Assistant (BYOK / Offline Ollama)</b> (Light • English UI)</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/screenshots/04_vipdf_welcome_minimalist.png" alt="Màn hình khởi đầu tối giản" />
      <br /><sub><b>Giao diện tối giản, chuyển đổi song ngữ VI / EN tức thì</b></sub>
    </td>
  </tr>
</table>

---

## Tính năng nổi bật (v2.4.0)

1. **Chỉnh sửa PDF giữ nguyên font gốc (4 tầng) & chuẩn hóa hình học hoàn hảo**
   - Tái sử dụng font nhúng trong PDF (kiểm tra glyph rỗng qua `fontTools`) hoặc khớp font hệ thống Windows đủ dấu tiếng Việt; giữ nguyên cỡ chữ, đậm/nghiêng, màu sắc, góc xoay và đường chân chữ.
   - Hỗ trợ hoàn chỉnh các file PDF bị **xoay trang (`90°/180°/270°`)**, **lệch gốc `CropBox`**, **khổ siêu nhỏ (`72–250 pt`, zoom 1000%)** và **khổ siêu lớn (`>2500 pt`)**.
2. **Giải mã tự động font tiếng Việt đời cũ (VNI-Windows, Mac-VNI `AVn*`, TCVN3/ABC & font ẩn tên `TTE*`)**
   - Tự động chuyển sang Unicode chuẩn khi đọc, tìm kiếm (`Ctrl+F`), sao chép (`Ctrl+C`), sửa trực tiếp, hỏi AI và xuất Word — kể cả sách dàn trang InDesign/Mac đời cũ (`AVnPalatino2`, `AVnGiovanni`, `VNI-Helve`, `.VnTime`).
3. **Siêu tốc trên sách khổng lồ (300 MB / 1.300+ trang) & Cứu hộ PDF bị hỏng**
   - **Page-Level Delta Undo** & xả đĩa tạm thông minh: sửa trang trên file 300 MB chỉ tốn vài MB RAM & vài chục mili-giây (giảm **~100× RAM**).
   - **Tìm kiếm siêu tốc (~500× nhanh hơn)** trên tài liệu >1.000 trang.
   - **Tự động cứu hộ PDF bị hỏng header 0 trang** từ các đối tượng `/Type /Page` còn nguyên vẹn.
4. **OCR Tiếng Việt Offline 100% trên CPU & Sửa chữ trực tiếp trên ảnh scan**
   - **RapidOCR PP-OCRv6 + VietOCR W8 ONNX (233 ký tự có dấu)** chạy hoàn toàn cục bộ trên CPU (kiểm tra toàn vẹn SHA-256).
   - Tự động đọc đúng thứ tự **sách trang đôi (Trái → Phải)**, nắn phối cảnh 4 điểm cho trang chụp nghiêng, cân bằng sáng giấy ố/bóng gáy, lọc mảnh rìa, khử dấu đỏ công văn, tự xoay thẳng trang bị scan ngang/ngược.
   - Nhấp thẳng vào dòng chữ trên ảnh scan để sửa hoặc xóa — tự hút màu giấy nền, màu mực và xoay khớp góc nghiêng.
5. **Đầy đủ công cụ văn phòng & Xuất Word / Excel chuẩn cột**
   - Bôi đen copy ở chế độ Đọc (`Ctrl+C`), In (`Ctrl+P`), Xoay trang & Xoay hàng loạt, Ghép/Tách PDF, **Cắt trang đôi sách scan thành 2 trang đơn**, Chèn ảnh & Chữ ký PNG trong suốt.
   - Xuất **Word (`.docx`/`.doc`)** & **Excel (`.xlsx`/`.csv`)** chuẩn cột từ cả PDF số và PDF scan.
6. **Trợ lý AI tùy chọn (BYOK hoặc Ollama Offline 100%)**
   - Hỗ trợ **Ollama Offline 100%** (tài liệu mật không bao giờ rời khỏi máy), hoặc tự gắn API Key riêng (Google Gemini mặc định `gemini-3.5-flash-lite` có tự động fallback khi 503, OpenAI-Compatible; API Key mã hóa cục bộ bằng **Windows DPAPI**).
   - Chat với PDF kèm trích dẫn bấm nhảy trang `[Trang X]`, Tóm tắt, Rà soát rủi ro hợp đồng, Vision AI OCR (chữ viết tay / dấu đỏ đè chữ) và AI sửa nhanh giữ nguyên font gốc.

---

## Vì sao chọn Vi PDF?

| Tiêu chí | Vi PDF (`v2.4.0`) | Các app "Free PDF" thường gặp |
|---|---|---|
| Lưu PDF sau khi sửa không watermark / không bắt trả tiền | **Miễn phí 100%** | Khóa nút Lưu / đóng dấu Watermark |
| Giữ nguyên font tiếng Việt gốc & giải mã VNI / TCVN3 / Mac-VNI | **Có (4 tầng)** | Thường lỗi dấu / vỡ font |
| OCR Tiếng Việt Offline chuyên sách scan (trang đôi, nghiêng, dấu đỏ) | **Có (CPU ONNX miễn phí)** | Yêu cầu gói Pro trả phí |
| Quyền riêng tư & Mã nguồn mở | **Zero Telemetry • AGPL-3.0** | Quảng cáo / tải file lên cloud |

---

## Tự build & chạy từ mã nguồn (Dành cho lập trình viên)

```powershell
git clone https://github.com/MTun2212/vi-pdf.git
cd vi-pdf
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt pytest
.\.venv\Scripts\python.exe run.py

# Chạy toàn bộ 70 bài kiểm thử tự động:
.\.venv\Scripts\pytest -v tests/
```

- **Đóng gói Portable EXE:** `pyinstaller --noconfirm Vi_PDF.spec`
- **Đóng gói Windows Installer (`Setup_x64.exe`):** `iscc installer\Vi_PDF_Setup.iss`
- **Đóng gói Microsoft Store MSIX:** `powershell -ExecutionPolicy Bypass -File store_msix\Build_MSIX_Store.ps1` (xem [STORE_SUBMISSION_CHECKLIST.md](STORE_SUBMISSION_CHECKLIST.md))

---

## Giấy phép & Quyền riêng tư
Phát hành miễn phí dưới giấy phép **GNU AGPL-3.0** bởi **Tun's Studio**.  
Xem [LICENSE](LICENSE), [PRIVACY_POLICY.md](PRIVACY_POLICY.md) và [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt).
