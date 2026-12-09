# Cập nhật và phát hành DTEmb

Repository chính thức: https://github.com/minhtuan5991/DTEmb. Các bộ portable đặt tại GitHub Releases, không commit EXE/DLL hoặc ZIP bản chạy vào Git.

## Dành cho người dùng

Tải ZIP tại [bản ổn định mới nhất](https://github.com/minhtuan5991/DTEmb/releases/latest), giải nén để có thư mục `DTEmb`, mở `DTEmb.exe` bên trong. Bản trước 0.8.0 chưa có bộ cập nhật, cần tải bản hiện tại thủ công lần đầu. Dự án `.muitheu` vẫn mở tiếp được. Bản 0.8.1 trở lên gọi PowerShell bằng đường dẫn hệ thống đầy đủ, hoạt động cả khi PATH không chứa thư mục PowerShell.

Từ 0.8.2, mặc định app kiểm tra sau khi mở khoảng 2 giây và mỗi 6 giờ. Chỉ nhận release ổn định mới hơn, không nhận draft hoặc prerelease. Khi có bản mới, popup có **Cập nhật ngay** và **Cập nhật sau**. Không hiện popup khi đã mới nhất hoặc mất mạng, và chờ đến khi xuất file/hộp thoại khác hoàn tất. Trong cùng phiên, một phiên bản chỉ nhắc một lần. Không cần đăng nhập GitHub.

**Cập nhật ngay** tải qua HTTPS, đối chiếu SHA-256/kích thước và hash từng file, rồi khởi động lại sau luồng hỏi lưu/không lưu/hủy của dự án. Hủy đóng cửa sổ để tiếp tục sửa mẫu được giữ nguyên. **Cập nhật sau**, Esc hoặc đóng popup giữ phiên làm việc và không cài khi thoát; lần mở sau sẽ nhắc lại. Bản đã tải sẵn vẫn được giữ để dùng lần sau. Trong **Trợ giúp → Cập nhật phiên bản…**, có thể chủ động cập nhật hoặc tắt tự kiểm tra khi mở. Không cưỡng bức đóng app. Bản dự phòng chỉ được xóa sau khi bản mới khởi động thành công.

Bộ cập nhật yêu cầu thư mục app có tên `DTEmb`, có `installed-files.json`, nằm ở nơi tài khoản hiện tại có quyền ghi. Không hỗ trợ tự nâng quyền quản trị. File người dùng bổ sung trong app được chuyển sang bản mới. File đi kèm đã chỉnh sửa được sao lưu tại `%LOCALAPPDATA%/DTEmb/updater/<mã>/recovered/`. Xung đột tên với file mới sẽ dừng cài để bảo toàn dữ liệu. Dự án và file xuất nên lưu ngoài thư mục app.

Nếu cập nhật không thành công, app cũ vẫn dùng được khi chưa đổi thư mục; nếu đổi thư mục thứ hai lỗi, helper trả lại bản cũ. Kiểm tra `error.log` trong thư mục updater trên. Có thể tải ZIP mới và giải nén ra nơi khác để mở. Không xóa thư mục `.DTEmb-backup-…` thủ công khi cần khôi phục. Bản 0.8.0 là portable chưa ký số; SHA-256 kiểm tra tính toàn vẹn của asset từ repository, không phải chữ ký Authenticode.

## Dành cho người phát triển

1. Sửa mã nguồn và chạy kiểm thử. Đổi cùng một phiên bản ở `muitheu/__init__.py` và `pyproject.toml`, thêm nội dung vào `docs/CHANGELOG.md`.
2. Commit và push `main`. Workflow CI trên Windows cài đúng dependencies, tải engine chính thức đã khóa hash và chạy pytest.
3. Tạo tag mới, không tái sử dụng tag đã phát hành:

```powershell
git add .
git commit -m "Release DTEmb X.Y.Z"
git push origin main
git tag vX.Y.Z
git push origin vX.Y.Z
```

4. Workflow Release kiểm tra tag trùng phiên bản mã nguồn, chạy test, build, so sánh source/frozen bytecode, thử EXE ở PATH chỉ có Windows, thử bản ZIP đã giải nén và xuất/đọc lại 5 định dạng. Sau đó tạo draft, upload ZIP + SHA256SUMS + update.json, xác nhận hash asset, rồi công bố bản ổn định. Nếu lỗi, draft không được app nhận; mở Actions để xem log và chạy lại sau khi giải quyết nguyên nhân.
5. Bản cài từ 0.8.0 sẽ nhận bản đó tự động. Chỉ dùng tag tăng phiên bản. Không sửa/chồng asset của release đã công bố.

Workflow dùng `GITHUB_TOKEN` tạm thời với quyền `contents: write`, không cần lưu PAT trong repo. Các action được ghim commit. Công cụ `tools/github_release.py` phục vụ phát hành thủ công trên máy phát triển, dùng Git Credential Manager hoặc biến môi trường GH_TOKEN/GITHUB_TOKEN; không ghi token ra file, app hoặc log.

Để build lại từ checkout sạch, chạy các lệnh trong README. `tools/bootstrap_vendor.py` tải Ink/Stitch 3.3.0 và ZigZag 0.1.18, kiểm tra SHA-256 trước giải nén. Mã nguồn upstream Ink/Stitch và giấy phép đã giữ tại `third_party/` để phân phối cùng app. Workspace có thể xóa cache, môi trường ảo và runtime tải về sau khi build; lần phát triển sau script tạo lại chúng.
