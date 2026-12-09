# DTEmb 0.8.2

Ứng dụng Windows tiếng Việt để số hóa ảnh và SVG/PDF vector thành file thêu. Các engine tạo mũi chạy cục bộ; chỉ tính năng cập nhật cần mạng. DTEmb mở tiếp dự án `.muitheu` của Mũi Thêu.

[Tải bản Windows mới nhất](https://github.com/minhtuan5991/DTEmb/releases/latest) · [Hướng dẫn cập nhật](docs/UPDATES.md) · [Lịch sử phiên bản](docs/CHANGELOG.md)

## Mở ứng dụng

- Máy đang phát triển: chạy `Mo-DTEmb.cmd`, hoặc `dist/DTEmb/DTEmb.exe`.
- Máy Windows x64 khác: tải ZIP từ Releases, giải nén **toàn bộ**, rồi mở `DTEmb/DTEmb.exe`. Giữ nguyên tên thư mục `DTEmb` và thư mục `_internal` bên trong để cập nhật tự động hoạt động.
- Không cần Python hay Inkscape trên máy sử dụng. Bản portable chưa ký số. Không chuyển riêng tệp EXE ra khỏi thư mục đã giải nén.

Từ **0.8.2**, app tự kiểm tra bản ổn định trên GitHub khoảng 2 giây sau khi mở và mỗi 6 giờ. Khi có bản mới, popup cho chọn **Cập nhật ngay** hoặc **Cập nhật sau**. Chọn ngay sẽ tải, xác minh SHA-256 rồi hỏi lưu mẫu trước khi khởi động lại. Chọn sau hoặc đóng popup sẽ giữ phiên làm việc, không âm thầm cài khi thoát; app nhắc lại ở lần mở kế tiếp. Vào **Trợ giúp → Cập nhật phiên bản…** để chủ động cập nhật hoặc tắt tự kiểm tra. Bản 0.7.0 trở về trước cần tải bản hiện tại thủ công một lần.

## Làm một mẫu

1. Chọn **Mở ảnh / vector** hoặc kéo PNG/JPG/WebP/SVG/PDF vào cửa sổ. PDF nhiều trang cho chọn trang; SVG/PDF vector giữ hình học và màu đã chuẩn bị. Chữ trong file vector cần chuyển thành path. Ảnh nhúng trong SVG/PDF không tự trở thành vector; các hiệu ứng, mask và gradient phức tạp cần chuẩn bị lại ở phần mềm vẽ.
2. Chọn chiều rộng theo mm, khung thêu và bảng chỉ. **Màu tối đa** là giới hạn, không thêm màu gần trùng chỉ để đủ số. Công cụ **Tạo mảng màu** là bước tùy chọn; có thể dùng ảnh gốc trực tiếp.
3. Chọn engine và kiểu mũi. Ink/Stitch 3.3.0 là nền cho chỉnh vùng và chữ; ZigZag 0.1.18 hỗ trợ luồng tương thích; Tatami gốc dành cho cấu hình cơ bản. Dự án cũ giữ engine và cách lập đường đã lưu.
4. Chỉnh góc, khoảng hàng, chiều dài, lót, bù co và chồng mép. Có thể chọn riêng từng vùng, đặt điểm vào/ra, đổi thứ tự và tối ưu đường nối bên trong vùng. Nếu không nối an toàn, app cắt và nhảy. Góc khác nhau giữa các vùng giúp thể hiện khối; lựa chọn cuối cùng cần thêu thử trên vải.
5. Xem **Sợi nổi**, **CAD**, **Ảnh gốc**, **So sánh**, hoặc phát đường kim. Preview tự cập nhật và tái sử dụng nhóm mũi không đổi; bản cũ được đánh dấu trong lúc tính. Khi thông số không hợp lệ, sửa lại để app tạo tiếp preview.
6. Chạy **Kiểm tra trước xuất**. Chọn lỗi rồi **Đến vị trí trên mẫu**, dùng **Sửa vùng…** để chỉnh. Nhấn **Bỏ đánh dấu** hoặc **Esc** để thoát điểm đánh dấu. Kiểm tra tọa độ/vượt khung chặn xuất; cảnh báo được ghi trong báo cáo.
7. Lưu dự án để sửa tiếp. **Xuất bộ file** tạo một thư mục mới chứa các định dạng đã chọn (**DST/PES/EXP/JEF/VP3**), PNG mô phỏng, CSV bảng chỉ, PDF sản xuất và JSON kiểm tra. Mở file trong phần mềm xưởng và thêu thử trước khi sản xuất.

**Chống hở mép · lớp thêu trước**: ô trong bảng thiết lập bên trái cho lớp Tatami thêu trước lấn nhẹ vào mảng tiếp giáp được thêu sau. Ảnh mới mặc định **0,20 mm**; có thể thử 0,15–0,30 mm hoặc đặt 0 để tắt. Hình học thêu thực sự thay đổi và được xuất vào file máy; không tô giả khe trắng trong preview. Biên ngoài, lỗ rỗng và khe tách có chủ đích được giữ. Đổi thứ tự lớp sẽ đổi phía chồng. Chỉ mảng đang bật và không bị lọc mới được dùng làm lớp che. Giá trị riêng của vùng có thể tăng thêm mức chồng tối thiểu của toàn mẫu. Áp dụng với Ink/Stitch, Tatami gốc và ZigZag; cột Satin/Run không tự nở bằng tùy chọn này. Dự án cũ không có thông số mới sẽ giữ 0 để tái tạo đúng đường kim; đặt 0,20 mm để áp dụng khi sửa lại mẫu. Chồng mép hỗ trợ giảm khe ở ranh giới, vẫn cần thêu thử theo vải và chỉ.

## Chỉnh vùng và chữ

- **Ctrl + nhấp** trên hình chọn nhanh vùng hoặc cả nhóm chữ; tiếp tục giữ Ctrl và kéo để di chuyển. Mỗi lần kéo là một bước hoàn tác. Hộp chữ cũng hỗ trợ Ctrl kéo để đặt chữ thay cho nhập X/Y.
- Công cụ đối tượng hỗ trợ kéo nút, thêm/bớt nút, đường Bézier, cột Satin hai biên và hướng Satin, thuộc tính riêng, lót riêng, bù hai biên, điểm vào/ra. Satin có nhánh hoặc lỗ cần chia thành các cột phù hợp.
- **Ctrl+Z / Ctrl+Y** hoàn tác/làm lại, tối đa 80 bước trong phiên. App mở dự án v1/v2/v3/v4. Mẫu bật chồng mép toàn mẫu lưu v4; mẫu không dùng thông số mới vẫn lưu v3 để mở lại bằng 0.8.1. Lịch sử hoàn tác không lưu trong file.
- Menu **Năng suất** có chữ thêu từ font đã số hóa, chữ cong/multi-line, phối màu và xuất tên hàng loạt từ CSV. Font Tiny cần kim/chỉ phù hợp chữ nhỏ; cỡ ngoài khuyến nghị có cảnh báo. Montecarlo có bộ ký tự tiếng Việt.
- Hiệu ứng hai màu theo hàng là thử nghiệm; không phải thuật toán Wilcom. Preview sợi 0,38 mm/40 wt chỉ là mô phỏng, không bảo đảm độ phủ thực tế. Chỉ, vải, lót, bù co và lực căng đều ảnh hưởng kết quả.
- Con lăn chỉ đổi ô số sau khi ô đó được chọn, không đổi khi lướt qua để cuộn bảng.

Các mẫu đầu vào và dự án kiểm thử nằm trong `examples/`. File chứa `0.1.2` là mẫu kiểm tra tương thích định dạng dự án cũ, được giữ để tránh làm hỏng dữ liệu cũ khi cập nhật.

## Phát triển và phát hành

Yêu cầu Windows x64, Python 3.12 và Git. Mã nguồn app nằm trong `muitheu/`; engine tải từ release chính thức, khóa phiên bản và SHA-256. Không đưa token GitHub vào mã nguồn hay app.

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe tools/bootstrap_vendor.py
$env:QT_QPA_PLATFORM='offscreen'
$env:DTEMB_NO_UPDATE='1'
.venv\Scripts\python.exe -m pytest -q
powershell -NoProfile -File tools/build.ps1 -SkipDependencies
.venv\Scripts\python.exe tools/verify_frozen_source.py
.venv\Scripts\python.exe tools/verify_packaged.py
.venv\Scripts\python.exe tools/verify_portable.py
```

`build.ps1` tạo lại môi trường/thư viện nếu cần, kiểm tra engine và tạo `dist/DTEmb/` cùng ZIP trong `release/`. Không build đè khi app đang mở. CI kiểm thử mỗi push/PR; đẩy tag `vX.Y.Z` sau khi đổi phiên bản sẽ build, kiểm tra và phát hành GitHub Release. Xem [quy trình cụ thể](docs/UPDATES.md). Các thư mục `.venv`, `.runtime`, `build`, `dist`, `release` là dữ liệu tái tạo được và không đưa lên Git.

Xem [kiến trúc](docs/ARCHITECTURE.md) và [thông báo thư viện bên thứ ba](THIRD_PARTY_NOTICES.md). Giữ nguyên giấy phép và nguồn tương ứng của các thành phần bên thứ ba khi phân phối. Repo công khai không tự thay đổi quyền sở hữu hoặc cấp giấy phép mới cho phần mã app của người dùng.
