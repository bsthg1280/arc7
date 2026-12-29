<p align="center">
  <img src="assets/arc7.png" alt="Arc7 Logo" width="128" height="128" />
</p>

<h1 align="center">Arc7 — Trình Nén & Giải Nén 7-Zip Chuyên Dụng</h1>

**Arc7** là ứng dụng GUI **GTK4 + Libadwaita** thuần GNOME Wayland (đồng bộ Liquid Glass với `MacTahoe-Dark`, icon màu `McMojave-circle` và nút cửa sổ hệ thống), kết hợp trải nghiệm tinh gọn của **MacPacker**, **Keka**, **Bandizip** và **KDE Ark** trên nền **`7zip 26.06` + `rar`/`unrar` + `tar` + `zstd`**.

## Tính năng chính
- **Màn hình Welcome Drop Zone chuyên dụng:** Kéo thả tệp nén để mở ngay, hoặc kéo thả tệp/thư mục thường để tạo gói nén mới. Hiển thị danh sách tệp nén gần đây kèm nút **Giải nén thông minh** 1 chạm.
- **Đa Tab & Gói nén lồng nhau (Nested Archives):** Mở nhiều tệp nén cùng lúc trong 1 cửa sổ. Bấm đúp vào `.zip`/`.7z`/`.tar.xz` nằm bên trong gói khác để duyệt tiếp mà không cần giải nén thủ công.
- **Cấu trúc gói nén & Thống kê tỷ lệ nén:** Thanh bên hiển thị dung lượng gốc → sau nén, % tiết kiệm, thuật toán, `Solid`, `Volumes`, trạng thái mã hóa/chỉ đọc và cây thư mục bên trong gói.
- **Tìm kiếm xuyên toàn bộ gói nén (`Ctrl+F`):** Lọc đệ quy mọi tệp ở mọi cấp thư mục con và hiện rõ vị trí chứa.
- **Xem trước trực tiếp trong gói nén (`Space` / `F4`):** Tự giải nén ngầm đúng 1 tệp vào bộ đệm tạm để xem ảnh (`.png`, `.jpg`, `.webp`...) và văn bản/code (`.txt`, `.md`, `.py`, `.json`...).
- **Giải nén thông minh (Smart Extract — `Ctrl+Shift+E`):** Tự tránh tạo thư mục lồng 2 lớp (`abc/abc/`). Hỗ trợ thêm *Giải nén tại đây*, *Giải nén vào thư mục con*, và *Giải nén tới...*.
- **Tạo & chỉnh sửa gói nén:** Tạo `.7z`, `.zip`, `.rar` (qua `rar` CLI nếu đã cài), `.zst` đơn lẻ, `.tar.zst` (Zstandard siêu nhanh), `.tar.xz`, `.tar.gz`, `.tar.bz2`, `.tar`, `.wim`; thêm/xóa/đổi tên trực tiếp trong `.7z`, `.zip`, `.tar`, `.wim`; mã hóa AES-256 + ẩn tên tệp (`-mhe=on`), chia volume, SFX.
- **Hỗ trợ rộng rãi định dạng 7-Zip:** Nhận diện toàn bộ định dạng phổ biến và đặc biệt mà `7z 26.06` hỗ trợ (gồm `RAR1–5` với fallback `unrar`, `ISO`, `DMG`, `WIM/ESD`, `MSI`, `CHM`, `CAB`, `DEB/RPM`, `PKG/XIP`, `EXT4`, `NTFS`, `APFS`, `QCOW2`, `VDI`, `VMDK`, `VHD/VHDX`, `SquashFS`...).
- **Công cụ tích hợp:** Kiểm tra toàn vẹn (`7z t` / `zstd -t`), Tính & so khớp 10 thuật toán Hash (`7z h -scrc*`), Benchmark CPU (`7z b`).

## Phím tắt nhanh
| Phím tắt | Chức năng |
| :--- | :--- |
| `Ctrl + O` | Mở tệp nén ở tab mới |
| `Ctrl + N` | Tạo tệp nén mới |
| `Ctrl + Shift + E` | Giải nén thông minh (Smart Extract) |
| `Ctrl + E` | Hộp thoại Giải nén tới... |
| `Ctrl + T` | Kiểm tra toàn vẹn gói nén (`7z t`) |
| `Ctrl + H` | Tính & so khớp mã kiểm tra Hash |
| `Ctrl + F` | Tìm kiếm xuyên toàn bộ gói nén |
| `Space` / `F4` | Ẩn / hiện Xem trước trực tiếp |
| `F9` | Ẩn / hiện Cấu trúc gói nén |
| `Alt + ↑` / `Backspace` | Lên thư mục cha / Quay lại gói cha |
| `Ctrl + W` | Đóng tab hiện tại |
| `Delete` | Xóa mục đang chọn trong gói nén hỗ trợ ghi |

## Cách chạy & Cài đặt
```bash
git clone https://github.com/bsthg1280/arc7.git
cd arc7
./install.sh
```
- Chạy ngay: `./run.sh [tệp_nén...]` hoặc `arc7 [tệp_nén...]`
- Kiểm thử: `python3 -m unittest discover -s tests -v`

## Yêu cầu hệ thống (Arch / Manjaro)
- `7zip`, `tar`, `zstd`, `gtk4`, `libadwaita`, `python-gobject`
- Tùy chọn: `rar` (AUR, bao gồm `unrar`) để hỗ trợ nén mới `.rar`
