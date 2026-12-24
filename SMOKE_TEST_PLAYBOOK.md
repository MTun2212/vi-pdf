# Vi PDF v2.3.0 — 7-Day Smoke Test & Launch Playbook

Bộ nội dung sẵn sàng đăng tải để kiểm chứng nhu cầu thực tế trong 7–14 ngày (chi phí \$0) trước khi mở rộng.

---

## 1. Danh sách 3 bước đăng phát hành đầu tiên (15 phút)
1. Tạo public repository trên GitHub (ví dụ `https://github.com/<username>/vi-pdf`), tải mã nguồn trong gói `release\Vi_PDF_v2.3.0_Source_GitHub.zip` lên nhánh `main`.
2. Vào **Settings → Pages → Source: Deploy from a branch (`main` / `/docs`)** để bật ngay Landing Page & đường dẫn Privacy Policy công khai (`https://<username>.github.io/vi-pdf/privacy.html`).
3. Vào **Releases → Draft a new release (`v2.3.0`)**: đính kèm `Vi_PDF_v2.3.0_Windows_x64.zip` (và `Vi_PDF_v2.3.0_Setup_x64.exe` nếu biên dịch bằng Inno Setup) + mã SHA-256 + link quét VirusTotal sạch.

---

## 2. Bài đăng mẫu (Tiếng Việt — cho nhóm Sách scan / Văn phòng / Voz / Tinh tế)

> **Chia sẻ miễn phí: Vi PDF — Phần mềm Windows sửa PDF giữ nguyên font gốc & OCR Tiếng Việt Offline chuyên sách scan (Mã nguồn mở, 0 Watermark)**
>
> Chào mọi người, mình vừa hoàn thiện và mở mã nguồn **Vi PDF (v2.3.0)** chạy trên Windows 10/11 vì quá ngán cảnh mấy app "Free PDF" cứ sửa xong bấm Lưu là bắt trả tiền hoặc dính watermark, còn OCR web thì vừa lỗi dấu tiếng Việt vừa ngại lộ tài liệu nội bộ.
>
> **Điểm mạnh nhất của Vi PDF:**
> - **Sửa chữ PDF giữ nguyên font gốc (4 tầng):** Tự tái sử dụng font nhúng trong PDF hoặc khớp font Windows đủ dấu tiếng Việt, giữ nguyên cỡ chữ, màu sắc, đường chân chữ — lưu sạch 100% không watermark.
> - **OCR Tiếng Việt Offline 100% trên CPU (RapidOCR + VietOCR ONNX):** Đã test thực chiến trên 27 sách scan cổ & văn bản (tự đọc đúng thứ tự **sách trang đôi Trái → Phải**, nắn phẳng **trang chụp nghiêng**, làm sạch giấy ố/bóng gáy, và **khử dấu đỏ** công văn).
> - **Sửa trực tiếp trên ảnh scan:** OCR xong bấm thẳng vào chữ trên ảnh scan để sửa — tự vá màu giấy nền và khớp đúng góc nghiêng trang chụp!
> - **Đủ đồ nghề thiết yếu:** Bôi đen copy khi đọc (`Ctrl+C`), In (`Ctrl+P`), Ghép/Tách PDF, **Cắt trang đôi sách scan thành 2 trang đơn**, Chèn chữ ký PNG trong suốt, Xuất Word (`.docx/.doc`) & Excel (`.xlsx/.csv`).
> - **Trợ lý AI tùy chọn & Quyền riêng tư tuyệt đối:** Zero Telemetry; hỗ trợ **Ollama Offline 100%** hoặc tự nhập API Key riêng (Gemini/OpenAI, mã hóa Windows DPAPI).
>
> **Link tải miễn phí & Mã nguồn mở (AGPL-3.0):** `<dán link GitHub Releases>`
> *(Mọi người dùng thử trên các file PDF khó nhất của mình rồi góp ý giúp mình hoàn thiện bản tiếp theo nhé!)*

---

## 3. Bài đăng mẫu (English — for Reddit `r/opensource`, `r/windows`, `r/SideProject`)

> **I built Vi PDF — a free, open-source (AGPL-3.0), zero-watermark Windows PDF editor with 4-tier original font preservation & local CPU OCR**
>
> Got frustrated with Windows "free" PDF editors locking Save/OCR behind paywalls or forcing watermarks, so I built **Vi PDF** (Python + PySide6 + PyMuPDF + ONNX Offline OCR):
> - **Edit & append PDF text while preserving the original embedded/system font**, baseline, size, and color.
> - **Offline CPU OCR** specialized for Vietnamese diacritics (also handles English), with 2-page spread reading order, 4-point perspective rectification for tilted scans, adaptive shadow flattening, and **direct inline scan-to-editable patching** (auto paper/ink/angle matching).
> - **Zero Telemetry, Local-First:** Includes Read-mode text copy, Print (`Ctrl+P`), Merge/Split PDFs, one-click Split 2-Page Book Spreads, transparent PNG signature placement, Word/Excel export, and optional BYOK Gemini/OpenAI or 100% offline Ollama AI.
>
> Source & Portable Windows x64 Release: `<GitHub URL>` — Feedback welcome!

---

## 4. Bảng theo dõi KPI Smoke Test 7 ngày
- **Lượt tải GitHub Release (7 ngày):** `< 100` (cần làm rõ GIF demo) | `300–1.000` (có nhu cầu thực rõ ràng → lên Microsoft Store ngay) | `> 2.000` (PMF mạnh → cân nhắc mở rộng B2B / bản Pro).
- **Số lỗi/góp ý thật từ người dùng:** Ghi toàn bộ vào GitHub Issues để ưu tiên cho `v2.4.0`.
- **Nhu cầu doanh nghiệp / cơ quan hỏi gói nội bộ:** Ghi nhận để quyết định Phương án 2 trong `market_strategy.md`.
