# pocketpane-mcp

*An MCP server that lets an AI (Claude Code, or any other MCP client) use a real iPhone from a Windows PC. The AI reads the screen as short lines of text instead of screenshots, the way Playwright MCP does for web pages. No Mac needed. On iOS 27 and later nothing has to be installed on the iPhone.*

Máy chủ MCP cho AI điều khiển iPhone thật từ máy tính Windows. AI đọc màn hình bằng những dòng chữ ngắn thay vì ảnh chụp, giống cách Playwright MCP làm với trang web:

```
{"count":3}
Button "Cài đặt" @34,72
Switch "Wi-Fi" ="1" @392,240
Cell "Màn hình & Độ sáng" @220,427
```

Mỗi dòng là một phần tử: loại, chữ hiện trên màn hình, giá trị (nếu có) và điểm để chạm. AI chạm theo chữ (`iphone_tap_element`) hoặc theo tọa độ (`iphone_tap`), và chỉ chụp ảnh khi chữ không đủ. Nhiều phần tử trùng tên thì máy chủ không chạm mà liệt kê chúng để AI chọn.

Phần này được tách ra từ ứng dụng [PocketPane](https://github.com/HienPhuong99/pocketpane).

## Tiết kiệm được bao nhiêu

Cùng màn hình trên một iPhone thật (iOS 27.3.1), đếm số ký tự AI phải đọc khi mỗi phần tử là một đối tượng JSON và khi là một dòng:

| AI đọc gì | JSON | Một dòng | Ngắn hơn |
|---|---:|---:|---:|
| Một trang trong Cài đặt | 2.168 | 463 | 4,7 lần |
| Mở Cài đặt rồi xem | 2.488 | 781 | 3,2 lần |
| Màn hình chính | 6.570 | 3.877 | 1,7 lần |
| 86 ứng dụng đã cài | 6.381 | 2.585 | 2,5 lần |

Cả một yêu cầu với AI thật (Claude Haiku, "mở Cài đặt và cho biết phiên bản iOS"), 5 lần mỗi cách, lấy giá trị ở giữa:

| Mỗi yêu cầu | JSON | Một dòng | Giảm |
|---|---:|---:|---:|
| Chữ nhận từ iPhone (ký tự) | 13.739 | 4.146 | 70% |
| Tổng token đầu vào | 55.817 | 45.410 | 19% |
| Chi phí quy đổi theo giá API | 0,0025 USD | 0,0015 USD | 41% |

Tổng token giảm ít hơn vì AI đọc lại hướng dẫn và danh sách công cụ ở mỗi bước; phần đọc lại đó được tính giá rẻ. Đây mới là một việc ngắn, việc khác có thể cho kết quả khác.

## Cần có

- Windows 10 hoặc 11, [Python](https://www.python.org/downloads/) 3.11 trở lên.
- **Apple Devices** từ Microsoft Store, hoặc iTunes từ [apple.com](https://www.apple.com/itunes/) (để có driver USB của Apple).
- iPhone đã bấm **Tin cậy** máy tính này và đã bật **Chế độ nhà phát triển** (*Cài đặt > Quyền riêng tư & Bảo mật*).
- iOS 27 trở lên: không cần cài gì lên iPhone. iOS 17 đến 26: cần WebDriverAgent, xem [bên dưới](#ios-17-đến-26).

## Cài đặt

Chạy trong PowerShell:

```powershell
python -m venv "$HOME\pocketpane-mcp"
& "$HOME\pocketpane-mcp\Scripts\python.exe" -m pip install "https://github.com/HienPhuong99/pocketpane-mcp/archive/refs/heads/main.zip"
```

Cắm cáp iPhone rồi kiểm tra. Lệnh này chỉ ra bước nào còn thiếu:

```powershell
& "$HOME\pocketpane-mcp\Scripts\python.exe" -m pocketpane_mcp.control doctor
```

Không thấy mục Chế độ nhà phát triển trên iPhone thì chạy lệnh trên với `reveal-dev-mode` thay cho `doctor`.

Thêm vào Claude Code:

```powershell
claude mcp add --scope user iphone -- "$HOME\pocketpane-mcp\Scripts\pocketpane-mcp.exe"
```

Chương trình khác có MCP thì khai báo một máy chủ stdio với đường dẫn tới `pocketpane-mcp.exe` đó. Xong, thử nhờ AI: *mở Cài đặt và cho tôi biết phiên bản iOS*.

**Không cần cáp (iOS 27 trở lên):** mỗi lần dùng qua cáp, máy chủ tự ghép máy tính này với iPhone, không hỏi trên iPhone. Từ đó AI dùng được iPhone qua cùng mạng Wi-Fi khi iPhone đang thức. Muốn chặn hẳn thì tắt Chế độ nhà phát triển trên iPhone. iOS 17 đến 26 luôn cần cáp.

## Công cụ

| Nhóm | Công cụ |
|---|---|
| Đọc màn hình | `iphone_list_elements`, `iphone_wait_for`, `iphone_scroll_collect`, `iphone_screenshot` |
| Thao tác | `iphone_tap_element`, `iphone_tap`, `iphone_swipe`, `iphone_long_press`, `iphone_type_text`, `iphone_press_button` |
| Ứng dụng | `iphone_list_apps`, `iphone_launch_app`, `iphone_terminate_app`, `iphone_open_url` |
| Gộp nhiều bước | `iphone_batch` |
| Thiết bị | `iphone_status`, `iphone_doctor`, `iphone_list_devices`, `iphone_select_device` |

## An toàn

- Chữ và ảnh trên màn hình iPhone được gửi cho AI bạn dùng. Đừng để AI mở thứ bạn không muốn gửi đi.
- AI có thể nhầm, và chữ trên màn hình (tin nhắn, trang web) có thể cố dụ nó. Máy chủ này **không** hỏi lại trước khi bấm Gửi, Mua hay Xóa: hãy giữ bước xin phép của chương trình AI và nhìn khi nó làm.
- Trên máy tính, máy chủ chỉ nói chuyện qua stdin/stdout với chương trình đã mở nó và không mở cổng nào cho máy khác.
- **Riêng iOS 17 đến 26:** khi đang chạy, WebDriverAgent mở cổng 8100 không có mật khẩu *trên iPhone*. Máy khác cùng Wi-Fi có thể xem và điều khiển iPhone, nên chỉ dùng trên mạng bạn tin.

## iOS 17 đến 26

Các bản này đi qua [WebDriverAgent](https://github.com/appium/WebDriverAgent) (WDA):

1. Tải `WebDriverAgentRunner.ipa` vào thư mục Downloads (một phiên bản cố định, có đối chiếu mã SHA-256):

   ```powershell
   & "$HOME\pocketpane-mcp\Scripts\python.exe" -m pocketpane_mcp.control get-wda
   ```

2. Cài tệp đó lên iPhone bằng [Sideloadly](https://sideloadly.io) với Apple ID của bạn. Apple ID miễn phí phải cài lại sau mỗi 7 ngày.
3. Trên iPhone: *Cài đặt > Cài đặt chung > Quản lý VPN & Thiết bị*, chọn Apple ID của bạn rồi bấm **Tin cậy**.
4. Chạy lại lệnh kiểm tra `doctor` ở phần Cài đặt. Từ đó máy chủ tự mở WebDriverAgent khi cần.

iOS 17.0 đến 17.3 còn cần quyền Administrator; nên cập nhật iOS.

## Giới hạn

- Mới thử trên iPhone thật chạy iOS 27.3.1. Đường WebDriverAgent (iOS 17 đến 26) mới có kiểm thử giả lập.
- Trò chơi, bản đồ và ứng dụng tự vẽ giao diện có thể không cho đọc phần tử nào; khi đó AI phải chụp ảnh.
- Nhật ký được ghi ra stderr, xem trong chương trình AI của bạn. Thư mục `%LOCALAPPDATA%\PocketPane` (dùng chung với ứng dụng PocketPane) giữ mã máy (UDID), địa chỉ Wi-Fi của iPhone và nhật ký WebDriverAgent: đừng đăng công khai các tệp đó.

## Phát triển

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e . pytest
.venv\Scripts\python.exe -m pytest -q tests
```

Kiểm thử không chạm tới iPhone đang cắm.

## Ghi nhận và giấy phép

- `pocketpane_mcp/control/usb.py`, `wda.py`, `__main__.py` và `tests/test_wda.py` lấy từ [0xCodez/iphone-mirror-windows](https://github.com/0xCodez/iphone-mirror-windows) (GPL-3.0), được HienPhuong99 sửa đổi từ tháng 11 đến tháng 12/2026. Lịch sử thay đổi nằm ở repo [pocketpane](https://github.com/HienPhuong99/pocketpane).
- Cách đọc màn hình iOS 27 dựa trên [iphone-control](https://github.com/Derrors/iphone-control) (MIT, xem [licenses/iphone-control-LICENSE](licenses/iphone-control-LICENSE)).
- [pymobiledevice3](https://github.com/doronz88/pymobiledevice3) nói chuyện với iPhone, [Appium WebDriverAgent](https://github.com/appium/WebDriverAgent) cho iOS cũ.

Giấy phép [GPL-3.0](LICENSE). Dự án không liên kết với Apple Inc.; iPhone và iOS là nhãn hiệu của Apple Inc.
