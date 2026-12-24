# Privacy Policy / Chính sách Quyền riêng tư — Vi PDF

**Last Updated / Cập nhật lần cuối:** December 2026 (v2.3.0)

---

## English

### 1. Overview & Local-First Processing
Vi PDF is a free, open-source desktop PDF reader, font-preserving editor, Vietnamese OCR, and optional AI assistant application for Windows.
- **No Telemetry or Tracking:** Vi PDF does **not** collect analytics, usage telemetry, advertising identifiers, crash uploads, or personal account data. We operate no backend servers.
- **100% Local Core Features:** Opening, reading, copying text, printing, merging/splitting, splitting 2-page spreads, inserting images/signatures, editing text with original font preservation, offline Vietnamese OCR, and exporting to Word (`.docx`/`.doc`) or Excel (`.xlsx`/`.csv`) are processed **entirely on your local device**.

### 2. Optional Network Features (User-Initiated Only)
The application only makes outbound network requests when **you explicitly trigger** one of the following optional features:
1. **Offline OCR Model Download (One-Time, Optional):** If pre-bundled offline OCR weights (`ocr_models/`) are not present next to the app, starting Offline Vietnamese OCR downloads public ONNX model weights (~42 MB) over HTTPS and verifies strict SHA-256 checksums before use. No document content is transmitted.
2. **Optional Third-Party Cloud AI Providers (BYOK):** If you enter your own API key in *AI & OCR Settings* and click Send / Summarize / AI Rewrite / Vision OCR, the relevant text or page image is sent directly over HTTPS to your chosen AI provider (Google Gemini API or OpenAI-compatible endpoint). Selecting **Offline Ollama** keeps all AI traffic strictly on `localhost`.
3. **Manual Check for Updates:** Clicking *Help → Check for Updates* queries the GitHub Releases HTTPS API with no user tracking data.

### 3. Local Storage & Data Control
Settings and caches are stored strictly in `%LOCALAPPDATA%\PDFStudio\` (shared across v2.x upgrades so downloaded OCR models are never re-downloaded). Optional API keys are encrypted locally using **Windows DPAPI**. You can view and clear all local cache, recent file history, and encrypted API keys anytime via **Help → Privacy Policy & Local Data → Clear Local Data & API Keys**.

---

## Tiếng Việt

### 1. Tổng quan & Nguyên tắc xử lý tại chỗ (Local-First)
Vi PDF là phần mềm miễn phí, mã nguồn mở (GNU AGPL-3.0) chạy trên Windows.
- **Không thu thập dữ liệu theo dõi (Zero Telemetry):** Ứng dụng không thu thập dữ liệu phân tích, quảng cáo hay tự động gửi báo cáo về bất kỳ máy chủ nào.
- **Xử lý 100% trên máy tính của bạn:** Đọc, copy, in ấn, ghép/tách, cắt trang đôi, chèn ảnh/chữ ký, sửa giữ font, OCR tiếng Việt Offline và xuất Word/Excel đều chạy cục bộ.

### 2. Kết nối mạng tùy chọn (Chỉ chạy khi bạn chủ động bấm)
1. **Tải model OCR Offline (1 lần nếu bản Portable chưa đóng gói sẵn):** Tải bộ trọng số ONNX công khai (~42 MB) qua HTTPS có khóa kiểm tra SHA-256. Không gửi nội dung PDF ra ngoài.
2. **Trợ lý AI đám mây (tùy chọn):** Chỉ gửi dữ liệu khi bạn tự nhập API Key riêng (mã hóa cục bộ bằng Windows DPAPI) và chủ động sử dụng AI; chọn **Ollama Offline** giữ 100% dữ liệu trên `localhost`.
3. **Kiểm tra phiên bản mới thủ công:** Chỉ gọi GitHub Releases API khi bạn chủ động bấm trong menu *Trợ giúp*.

### 3. Quyền xóa dữ liệu
Bạn có thể mở thư mục dữ liệu hoặc xóa sạch toàn bộ cache, lịch sử tệp và khóa API đã lưu bất cứ lúc nào tại **Trợ giúp → Quyền riêng tư & Dữ liệu cục bộ**.
