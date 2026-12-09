# Kiến trúc DTEmb

Ứng dụng desktop PySide6/Qt, Python 3.12; không có backend, không gửi ảnh hoặc dự án lên dịch vụ số hóa. GitHub chỉ dùng tải release khi cập nhật.

| Thành phần | Vai trò |
|---|---|
| `artwork`, `segmentation`, `vectorize` | Đọc ảnh, tách bảng màu có giữ vùng tối/chi tiết và gộp nhiễu; tạo mảng màu là tùy chọn |
| `vector_import`, `pdf_import` | SVG/PDF vector vào hình học Shapely, giữ lỗ và màu mảng; không suy luận vector từ ảnh nhúng |
| `engines`, `inkstitch_engine`, `object_engine` | Chọn adapter, dựng SVG có thông số thêu rồi gọi CLI Ink/Stitch; nhãn lót/phủ, góc, Satin và bảo vệ đường nối |
| `zigzag_engine`, `stitches` | ZigZag CLI chính thức hoặc Tatami gốc; giữ tương thích dự án cũ |
| `editor`, `object_ops`, `edit_canvas`, `selection` | Hình học, thuộc tính, Ctrl chọn/kéo, Undo/Redo |
| `lettering`, `productivity`, `effects` | Dữ liệu font thêu Ink/Stitch, nhóm chữ, phối màu, CSV và thử nghiệm phối hai màu |
| `coverage`, `preflight`, `dstcheck` | Đánh giá độ phủ/đường kim, xác minh tọa độ và đọc DST độc lập |
| `export`, `production` | File máy thêu qua pyembroidery, đọc lại tọa độ; PDF/PNG/CSV/JSON theo từng thư mục bộ mẫu |
| `plan_cache`, `preview`, `ui` | Tác vụ nền có token hủy, tái dùng nhóm không đổi, mô phỏng và giao diện tiếng Việt |
| `updater`, `update_ui`, `assets/apply-update.ps1` | GitHub Releases, xác minh tải/giải nén, cài sau thoát, giữ file người dùng và bản dự phòng |

Runtime Ink/Stitch và ZigZag dùng binary nguyên bản, khóa phiên bản/hash tại `vendor/*/ORIGIN.json` và `tools/bootstrap_vendor.py`. Build không commit các binary lớn; portable vẫn kèm runtime để chạy ngoại tuyến. Mã nguồn, các thông báo phụ thuộc và GPL source được giữ trong gói phát hành.

`tests/` kiểm tra thuật toán, an toàn nhập file, xuất/đọc lại, cache, sửa đối tượng, thao tác UI và cập nhật. `examples/` chỉ giữ đầu vào mẫu tổng hợp và dự án hồi quy; mẫu schema cũ cần giữ. `tools/verify_packaged.py` và `verify_portable.py` thử bản chạy thật khi PATH không có Python.

Độ phủ và preview sợi là mô hình hiển thị/ước tính. Không có thuật toán riêng của Inkica hoặc Wilcom trong app; engine, khả năng SVG/PDF và các giới hạn được công bố trong README. Bù co, lót và góc cần kiểm tra bằng thêu thử; số mũi lớn không tự bảo đảm phủ kín vải.
