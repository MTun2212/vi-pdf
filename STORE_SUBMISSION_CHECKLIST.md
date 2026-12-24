# Microsoft Store Submission Checklist — Vi PDF v2.4.0

Tài liệu kiểm tra tiêu chuẩn đăng tải phần mềm miễn phí **Vi PDF** lên **Microsoft Store** (Windows 10/11 x64 — định dạng **MSIX Desktop Bridge**, lệ phí đăng ký Developer cá nhân = **\$0** tại `storedeveloper.microsoft.com`, Microsoft tự ký số MSIX miễn phí).

## 1. Hạng mục kỹ thuật, bảo mật & pháp lý đã tự kiểm định đạt chuẩn
- [x] **Tên thương hiệu độc quyền (`Vi PDF`)**: Tránh trùng nhãn hiệu thương mại *Qoppa PDF Studio* (Policy 10.12).
- [x] **PE Security & Manifest (`assets/app.manifest`)**: `asInvoker`, `uiAccess="false"`, `dpiAwareness=PerMonitorV2`, `longPathAware=true`, `x64`, `ASLR`, `DEP/NX`, `HighEntropyVA`, `CFG`, **tắt UPX (`upx=False`)**.
- [x] **Quét mã độc Windows Defender (`MpCmdRun.exe`)**: 0 mối đe dọa trên cả Portable EXE và Store `--onedir`.
- [x] **Tương thích thư mục chỉ đọc (`WindowsApps`) & 100% Offline Testable (Policy 10.2.3 & 10.3)**:
  - Nhúng sẵn bộ model VietOCR Offline (~42 MB, khóa SHA-256) trong `store_msix\App\ocr_models\`.
  - Mọi dữ liệu người dùng ghi vào `%LOCALAPPDATA%\PDFStudio\`, xem & xóa dễ dàng tại **Trợ giúp → Quyền riêng tư & Dữ liệu cục bộ**.
- [x] **Bản quyền mã nguồn mở đầy đủ**: Có tệp `LICENSE` (GNU AGPL-3.0 gốc), `THIRD_PARTY_NOTICES.txt` (16 thư viện, Qt6 LGPL-3.0 tách DLL động trong `--onedir`), và hộp thoại xem trực tiếp trong app.
- [x] **Bộ tài sản MSIX hoàn chỉnh (`store_msix\`)**: `AppxManifest.xml` (4-part version `2.4.0.0`, chỉ `runFullTrust` + `.pdf` association, `en-US` & `vi-VN`) và đủ 27 ảnh PNG logo/tile/splash thương hiệu **Vi PDF**.
- [x] **Landing Page & Privacy Policy URL sẵn sàng (`docs/privacy.html`)**: Chỉ cần bật GitHub Pages trên thư mục `/docs`.

## 2. 4 bước nộp lên Microsoft Store (Chi phí \$0)
1. Đăng ký tài khoản Developer cá nhân miễn phí tại `https://storedeveloper.microsoft.com` (xác minh CCCD/hộ chiếu + selfie) và giữ tên **Vi PDF** trên Partner Center.
2. Đưa mã nguồn lên GitHub public repo + bật GitHub Pages (`docs/`) để lấy URL `https://mtun2212.github.io/vi-pdf/privacy.html` dán vào mục *Privacy policy URL* trên Partner Center.
3. Cài miễn phí Windows 11 SDK (`winget install Microsoft.WindowsSDK.10.0.26100`), điền `Identity Name` & `Publisher` từ Partner Center vào `store_msix\AppxManifest.xml`, chạy `store_msix\Build_MSIX_Store.ps1` để tạo `Vi_PDF_v2.4.0_x64.msix` và kiểm định bằng WACK (`appcert.exe`).
4. Upload `.msix` lên Partner Center kèm ghi chú cho người duyệt: *"Core PDF reading, font-preserving editing, Merge/Split, 2-Page Spread splitting, PNG signature insertion, Printing, Word/Excel export, and Offline Vietnamese OCR work 100% locally with zero login or API key (click 'Open Sample' on the welcome screen to test immediately)."*
