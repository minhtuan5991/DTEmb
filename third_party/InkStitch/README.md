# Ink/Stitch 3.3.0, nguyên bản upstream

Nguồn: https://github.com/inkstitch/inkstitch/releases/tag/v3.3.0

- Runtime: `inkstitch-v3.3.0-windows-64bit.zip`, 108.129.762 bytes.
- SHA-256 ZIP: `992a0aec0cf05ad3af1e68e89acd3a0ec65434f4e1d1a418eb54df106984addb`.
- SHA-256 EXE: `81cfcaae81598171b3889c28dd51322e510cf87a6ff81906af36e2ce5c0b3a8f`.
- Source gắn tag: `inkstitch-3.3.0-source.zip`, lấy từ `https://github.com/inkstitch/inkstitch/archive/refs/tags/v3.3.0.zip`.
- SHA-256 source ZIP: `a30f1dabceb50b5a8a32e4ca9280a76e3eafeb1490dfd0b6a7fe7851b3ebddfa`.
- Bản quyền và điều kiện sử dụng: `LICENSE`, GPL-3.0-or-later. Giữ các giấy phép/thông báo phụ thuộc trong runtime upstream.

Mũi Thêu giữ nguyên toàn bộ thư mục runtime tại `muitheu/vendor/inkstitch/runtime`. Không sửa binary. Adapter chạy `bin/inkstitch.exe --extension=output --format=json regions.svg` cục bộ. SVG gửi vào có phiên bản namespace 4 và marker gốc tọa độ; không cần Inkscape để gọi lệnh này.

Để dựng Ink/Stitch từ source, giải nén archive và làm theo README/hướng dẫn phát triển trong repo của tag tương ứng. Source có cấu hình build và danh sách phụ thuộc upstream; cần lấy các phụ thuộc phát triển theo hướng dẫn đó. Source của Mũi Thêu và adapter cũng đi kèm trong `source/`; hướng dẫn build app ở README gốc.

Xem `THIRD_PARTY_NOTICES.md` của app trước khi phân phối lại. Gọi qua tiến trình riêng không tự tạo ngoại lệ GPL cho mọi trường hợp kết hợp/phân phối.
