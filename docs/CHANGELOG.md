# Lịch sử DTEmb

## 0.8.2

- Kiểm tra cập nhật khi mở app, hiện popup Cập nhật ngay / Cập nhật sau. Để sau hoặc đóng popup không tải/cài âm thầm khi thoát; nhắc lại ở phiên kế tiếp. Cập nhật ngay giữ luồng hỏi lưu mẫu trước khi khởi động lại.
- Chống hở mép theo thứ tự lớp: Tatami thêu trước lấn vào mảng tiếp giáp thêu sau, mặc định 0,20 mm cho ảnh mới. Không nở biên ngoài, lấp lỗ rỗng hoặc nối khe tách có chủ đích. Có hiệu lực trong file xuất ở cả ba engine.
- Giữ đường kim dự án cũ khi thông số chồng mép mới chưa được bật; tránh đề nghị cài bản đã tải cũ hơn hoặc bằng phiên bản hiện tại.

## 0.8.1

- Gọi Windows PowerShell bằng đường dẫn hệ thống đầy đủ. Bước cài và dọn bản dự phòng không phụ thuộc PowerShell có trong PATH.
- Kiểm chứng tải từ release công khai, giữ file người dùng, mở EXE mới và dọn bản dự phòng sau khởi động.

## 0.8.0

- Repository công khai chính thức và cập nhật tự động qua GitHub Releases. Tải nền, kiểm tra SHA-256 và cài khi đóng app; có tùy chọn tắt hoặc khởi động lại để cập nhật.
- Cài theo thư mục staging/dự phòng, giữ file người dùng; phục hồi file đi kèm đã sửa. Chỉ dọn bản dự phòng sau khi bản mới mở thành công.
- CI và workflow phát hành Windows khi đẩy tag. Engine tải từ upstream với phiên bản/hash cố định.
- Giữ một bản portable ở `dist/DTEmb`; gói ZIP chứa thư mục `DTEmb`. Bỏ runtime trùng lặp và dữ liệu kiểm tra cũ khỏi gói nguồn.

## 0.7.0

Đổi tên thành DTEmb, hiển thị phiên bản; gom bộ xuất vào thư mục riêng; cập nhật preview và cache vùng không đổi; Ctrl chọn/kéo vùng hoặc nhóm chữ; kéo chữ trong hộp tạo chữ; chỉnh/thoát đánh dấu kiểm tra; hộp xuất cuộn được ở màn hình thấp.

## 0.6.0

Chữ thêu từ bốn font đã số hóa, tiếng Việt Montecarlo, chữ cong và nhiều dòng; phối màu, xuất tên CSV và hiệu ứng hai màu thử nghiệm.

## 0.5.0

Chỉnh hình học vùng, nút/Bézier, cột Satin, thuộc tính/lót/bù hai biên, điểm vào/ra, thứ tự, Undo/Redo và kiểm tra trước xuất.

## 0.4.0

Tích hợp Ink/Stitch 3.3.0, nhập SVG/PDF vector, chỉnh góc từng vùng, tối ưu đường nối/độ phủ và hồi phục sau thông số sai.

## 0.1–0.3

Nền ứng dụng Mũi Thêu: số hóa ảnh, Tatami gốc và ZigZag, bảng chỉ, xuất 5 định dạng, chuẩn bị mảng màu tùy chọn và mô phỏng sợi. Dự án schema cũ tiếp tục có mẫu kiểm thử tương thích.
