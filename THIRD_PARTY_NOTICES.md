# Thư viện bên thứ ba

DTEmb (tên trước đây: Mũi Thêu) là ứng dụng độc lập, dùng các thư viện công khai dưới đây.

| Thư viện | Giấy phép công bố | Nguồn |
|---|---|---|
| Python | PSF License | https://www.python.org/ |
| PySide6 / Qt for Python / Shiboken | LGPL v3 / GPL v3 / giấy phép thương mại; bản này dùng thư viện liên kết động | https://doc.qt.io/qtforpython-6/licenses.html |
| Pillow | HPND (PIL Software License) | https://github.com/python-pillow/Pillow |
| NumPy | BSD-3-Clause và thông báo đi kèm wheel | https://github.com/numpy/numpy |
| OpenCV | Apache-2.0 và các thông báo đi kèm wheel | https://github.com/opencv/opencv-python |
| Shapely / GEOS | BSD-3-Clause / LGPL-2.1 | https://github.com/shapely/shapely |
| pyembroidery | MIT | https://github.com/EmbroidePy/pyembroidery |
| ZigZag CLI 0.1.18 | Apache-2.0, NOTICE và giấy phép phụ thuộc kèm theo | https://github.com/simpsoka/zigzag |
| Ink/Stitch 3.3.0 | GPL-3.0-or-later và giấy phép phụ thuộc trong runtime upstream | https://github.com/inkstitch/inkstitch/releases/tag/v3.3.0 |
| svgelements 1.9.6 | MIT | https://github.com/meerk40t/svgelements |
| defusedxml 0.7.1 | PSF License | https://github.com/tiran/defusedxml |
| pypdf 7.2.0 | BSD-3-Clause | https://github.com/py-pdf/pypdf |
| ReportLab | BSD | https://www.reportlab.com/ |
| charset-normalizer | MIT | https://github.com/jawah/charset_normalizer |
| PyInstaller | GPL với ngoại lệ bootloader cho phép phân phối ứng dụng đóng gói | https://pyinstaller.org/en/stable/license.html |

Các DLL nằm trong `_internal` để giữ mô hình liên kết động. Thư mục `licenses` trong bản portable có văn bản giấy phép từ các gói đã dùng để build. Mã nguồn app và hướng dẫn build được bàn giao cùng workspace. Segoe UI được đọc từ bản Windows trên máy sử dụng, không phân phối lại font Windows. Hai PNG mẫu và biểu tượng ứng dụng được tạo riêng cho dự án bằng mã nguồn trong `samples.py` và `tools/make_icon.py`.

ZigZag CLI được phân phối nguyên bản từ release chính thức v0.1.18, chạy như tiến trình cục bộ, không cần tài khoản hoặc kết nối mạng. `muitheu/vendor/zigzag/ORIGIN.json` ghi nguồn và SHA-256; LICENSE, NOTICE và THIRD-PARTY-NOTICES.md của ZigZag đi kèm binary.

Ink/Stitch được phân phối nguyên bản từ ZIP Windows x64 chính thức v3.3.0, bao gồm các thành phần đi kèm trong runtime. `muitheu/vendor/inkstitch/ORIGIN.json` ghi nguồn, SHA-256 của ZIP và EXE; adapter kiểm tra EXE với digest cố định trước khi chạy. Adapter của Mũi Thêu trao đổi SVG/JSON qua CLI; không sao chép hoặc import module nội bộ của Ink/Stitch. Mã nguồn tương ứng của tag v3.3.0 và LICENSE được cung cấp tại `source/third_party/InkStitch/` và `licenses/InkStitch/` trong portable; upstream: https://github.com/inkstitch/inkstitch/tree/v3.3.0. Archive chứa hướng dẫn build và danh sách phụ thuộc của upstream. Source của app, adapter và hướng dẫn build cũng được bàn giao trong `source/`.

Ink/Stitch vẫn thuộc GPL-3.0-or-later. Việc gọi tiến trình riêng không tự tạo ngoại lệ GPL cho mọi cách kết hợp/phân phối; việc bàn giao này không thay giấy phép hay quyền sở hữu phần app của người dùng. Khi phân phối lại cần giữ các thông báo, giấy phép và mã nguồn tương ứng, đồng thời xem xét điều kiện của toàn bộ cách phân phối. VTracer và PEmbroider chưa được nhúng.

Từ 0.6.0, công cụ chữ thêu đọc dữ liệu SVG và font.json nén trong runtime Ink/Stitch, tại `_internal/muitheu/vendor/inkstitch/runtime/fonts/src/`. Bốn font đưa vào giao diện có giấy phép riêng trong thư mục của chúng, được giữ nguyên cùng bản portable và bản source:

| Dữ liệu font | Thông báo tác giả/nguồn trong gói | Giấy phép đi kèm |
|---|---|---|
| glacial_tiny | Françoise Lapierre Baillet; phái sinh Glacial Indifference | SIL Open Font License 1.1 |
| excalibur_KOR | Corinne Renaud; Excalibur Nouveau | Public Domain theo LICENSE của font |
| montecarlo | The MonteCarlo Project Authors (2011); chuyển cho Ink/Stitch | SIL Open Font License 1.1 |
| neon_blinking | gluk (1997–2008); phái sinh Sportrop | SIL Open Font License 1.1 |

Không đổi tên hoặc chỉnh dữ liệu font gốc. Mã bố trí chữ của app đọc định dạng dữ liệu công khai, giữ các đường cột Satin/lót/Run rồi gọi CLI Ink/Stitch. Hiệu ứng hai màu theo hàng là mã riêng của app, không sử dụng thuật toán hay dịch vụ Wilcom.
