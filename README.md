# Vuiz Getlink API

Dịch vụ Python cho `vuiz.net/getlink` dùng yt-dlp để tìm nguồn video, bộ xử lý riêng cho nhạc Suno, FFmpeg để ghép hoặc chuyển đổi và Redis/RQ để chạy job. Trong các nguồn video, chỉ YouTube có thêm tùy chọn MP3.

API nhận URL của từng video công khai trên 34 dịch vụ phổ thông và 51 dịch vụ trong nhóm 18+.

- YouTube (cả Shorts), TikTok, Instagram, Facebook, X/Twitter, Vimeo, Dailymotion, Douyin, Bilibili và Streamable.
- Twitch (clip và video đã lưu), Kick (clip và video đã lưu), Pinterest, Odysee, TED, VK Video, Weibo, Niconico, 9GAG và Loom.
- Internet Archive, VideoPress, BitChute, JW Player, CNN, Fox News, Daily Mail, Stream.cz, Weverse (video và bản phát lại) và Bluesky.
- Snapchat Spotlight, bài đăng video LinkedIn, video do Tumblr lưu trữ và bài đăng Threads trên cả hai miền `threads.net` và `threads.com`.

### Video người lớn (18+)

Trang GetLink Video dùng chung biểu mẫu và API cho nhóm này. Xem danh sách tên miền tại `GET /api/v1/providers` và quy tắc URL trong [app/adult.py](app/adult.py). Chỉ nhận video công khai mà người dùng có quyền tải. Mỗi URL phải khớp tên miền, đường dẫn và bộ trích xuất yt-dlp cụ thể. Không theo kết quả nhúng sang website khác, không dùng Generic, tài khoản, playlist, livestream hay nội dung cần thanh toán. Phản hồi còn tùy thuộc khả năng truy cập từ máy chủ và tình trạng từng nguồn.

Kết quả 18+ không dùng cache trích xuất chung. API vẫn lưu lựa chọn định dạng tạm thời theo chủ sở hữu để tạo job. Clip RedGIFs có thể là MP4 không có âm thanh. Các nguồn khác vẫn áp dụng kiểm tra âm thanh thông thường.

Khi cập nhật danh sách, chạy lệnh dưới đây trong môi trường Python của backend với hai repo đặt cạnh nhau. Kiểm tra thay đổi của JSON trước khi triển khai backend rồi tới giao diện.

```sh
python -m app.adult > ../vuiz.net/config/getlink-adult.json
python -m pytest -q tests/test_adult.py
```

### Các dạng đường dẫn

Trong GetLink Video, dán đường dẫn tới một bài đăng, Reel, IGTV hoặc Story công khai còn hiệu lực. Với Instagram Highlights và bài đăng có nhiều video, mỗi yêu cầu chỉ chọn một video. Nếu nguồn yêu cầu đăng nhập, dịch vụ không dùng tài khoản hoặc cookie người dùng.

Link rút gọn `pin.it`, `lnkd.in`, `v.douyin.com` và link chia sẻ Facebook, Threads chỉ được mở khi chuyển hướng đến đúng nền tảng. Với Pinterest, chỉ chấp nhận ghim riêng có video.

Tùy chọn MP4 từ TikTok và Douyin có trường `watermark` khi nguồn cung cấp thông tin này. Gửi đúng `format_id` mà API trả về, kể cả hậu tố `-wm`. Với ảnh động X trên `video.twimg.com/tweet_video/`, gửi `action=download` và `format_id=gif`. Worker tạo GIF lặp, tối đa 60 giây, 15 khung hình/giây và cạnh dài 640 px.

Xem `GET /api/v1/providers` để lấy danh sách miền. Không xử lý playlist video, livestream đang phát hay nội dung cần tài khoản. Một nguồn có thể giới hạn theo khu vực hoặc từ chối yêu cầu. Chỉ tải nội dung bạn có quyền sử dụng.

## Chạy trên máy phát triển

Trên Windows với Docker Engine trong Ubuntu WSL, chạy từ thư mục dự án bằng PowerShell.

```powershell
.\scripts\start.ps1
```

Giữ terminal mở nếu WSL tự dừng khi không có tiến trình tương tác. Script tạo `.env` khi chưa có, giữ nguyên khóa hiện tại và chờ API sẵn sàng. Dừng cụm dịch vụ từ terminal khác bằng `wsl -d Ubuntu -- docker compose down`.

Trên Linux hoặc máy có Docker Compose trực tiếp, dùng các lệnh sau.

```sh
python3 scripts/init_env.py
docker compose up -d --build --wait
docker compose ps
curl -fsS http://127.0.0.1:8080/api/v1/health
```

Mở [Swagger](http://localhost:8080/docs) và chọn **Authorize**. Dùng giá trị `API_KEY` trong `.env` trên máy phát triển. Tránh đưa khóa vào frontend hoặc log. Khi đổi cổng, cập nhật cả `PORT` và `PUBLIC_BASE_URL`.

## Kết nối Vuiz.net

Laravel dùng `YtdlpClient` để gửi khóa và mã chủ sở hữu được tạo từ phiên trình duyệt. Điền hai biến sau trong `.env` của Laravel. Thay giá trị minh họa của khóa bằng cùng giá trị `API_KEY` bên Python.

```dotenv
YTDLP_GETLINK_URL=http://127.0.0.1:8080
YTDLP_API_KEY=<cùng khóa với API Python>
```

Sau khi cập nhật cấu hình, chạy `php artisan i18n:generate` và `npm run build` trong thư mục Laravel. Nếu dùng cache cấu hình hoặc route, tạo lại cache theo quy trình triển khai của Vuiz. Để tắt tích hợp mới, bỏ trống `YTDLP_GETLINK_URL`. Provider YouTube sẽ dùng lại `YTDLP_API_URL`.

Suno dùng API Python cho toàn bộ quá trình lấy thông tin, ảnh bìa và tạo tệp. Các dịch vụ nhạc khác dùng provider gốc của Laravel. Giữ `YTDLP_API_URL` trỏ tới API cũ phục vụ YouTube Music ngay cả khi bật API video.

Trên [trang video cục bộ](http://127.0.0.1:8000/getlink/video), dán URL và chọn một dòng chất lượng trong tab **Video** hoặc **Audio**. **Down** tải trực tiếp từ nguồn. **Render & Down** tạo job rồi tự tải khi xong. Có thể chuyển tab để chọn định dạng khác trong lúc chờ. Nút **Down** sau khi render cho phép tải lại file đã tạo cho đến khi hết hạn.

Vue gửi POST tới Laravel qua các action `job-create`, `job-status`, `job-cancel`. Mỗi thao tác dùng ticket, chữ ký và CSRF của Vuiz. Kiểm tra trạng thái mỗi 3 giây có hạn mức riêng. Người dùng vẫn có thể dùng các provider khác của Laravel.

## API cho backend

Gửi `Authorization: Bearer <API_KEY>` và `X-Getlink-Owner: <mã phiên ẩn danh>` với cùng giá trị trong suốt một luồng. Nếu bỏ header chủ sở hữu, các request dùng chung phạm vi mặc định. Chỉ đặt header này từ backend đáng tin cậy. Health check và link file đã ký không cần Bearer.

| Phương thức | Đường dẫn | Kết quả |
|---|---|---|
| POST | `/api/v1/extract` | Metadata, `data.extract_id` và `data.download_links` |
| GET | `/info?url=...` | Dạng tương thích Laravel gồm `info`, `downloads`, `extract_id` |
| POST | `/api/v1/jobs` | HTTP 202, nhận `data.job_id` |
| GET | `/api/v1/jobs/{job_id}` | Trạng thái, tiến độ và kết quả |
| DELETE | `/api/v1/jobs/{job_id}` | Hủy khi đang chờ hoặc đang xử lý |
| GET, HEAD | `/api/v1/files/{job_id}/{filename}?expires=...&token=...` | Tải file đã ký, hỗ trợ Range |
| GET | `/api/v1/providers` | Nguồn được hỗ trợ |
| GET | `/api/v1/stats` | Số worker và số job đang chờ, đang chạy |
| GET | `/api/v1/health` | Kiểm tra API và kết nối Redis |

### Lấy thông tin

```json
{"url":"https://youtu.be/YE7VzlLtp-4"}
```

`data.requires_conversion` là boolean chung cho mọi nguồn. Giá trị `true` cho biết phải chuyển đổi trước khi tải. Với playlist, cờ này chỉ bật khi tất cả bài đều cần chuyển đổi. Đọc `data.tracks[i].requires_conversion` để chọn thao tác cho từng bài trong danh sách hỗn hợp. Dùng `extract_id` của bài và `format_id` trong `download_links.audio` khi tạo job.

Với video, đọc `data.download_links.video` cho MP4 có tiếng và `data.download_links.audio` cho MP3. Mỗi lựa chọn có `format_id`, `quality`, `type`, `mimeType`, `filename` và `requires_job`. Việc ghép luồng hoặc cho phép chọn thêm MP3 có thể cần `requires_job=true` dù `requires_conversion=false` ở cấp kết quả. Với video ngoài YouTube, nhóm `audio` luôn rỗng và cả hai cách tạo job MP3 đều trả HTTP 422. API giữ thông tin các luồng hình và tiếng rời trong Redis.

Nếu nguồn chỉ có hình và không có luồng âm thanh để ghép, API trả HTTP 422 với `no_audio`. Khi thiếu thời lượng, API có thể tính từ danh sách HLS đã kết thúc hoặc dùng FFprobe đọc phần đầu file MP4. Mỗi lần kiểm tra giới hạn ở 256 KiB dữ liệu. Nếu vẫn không xác định được thời lượng hoặc vượt giới hạn, API trả `unsupported_duration`.

### Nhạc Suno

Gửi URL `https://suno.com/song/{uuid}` hoặc `https://suno.com/playlist/{uuid}` qua `POST /api/v1/extract`. Link `/s/{code}` chỉ được chấp nhận khi chuyển hướng thẳng tới một trong hai dạng trên. Route tương thích video `/info` không nhận Suno.

- Bài hát có thể công khai hoặc được chia sẻ bằng link. URL bài hát có tham số `?sh=...` và link ngắn chuyển hướng đến bài đó đều trả cùng ID. Bài không niêm yết không được đưa vào cache dùng chung hay lịch sử công khai của Vuiz.
- Mỗi bài chỉ có một lựa chọn trong `download_links.audio`. Gửi `action=download` với `format_id=mp3-192` và `extract_id` của bài để tạo MP3 192 kbps. Link tải đã ký chỉ xuất hiện sau khi hoàn thành.
- Kết quả `playlist` có `tracks` theo thứ tự gốc. Dùng `extract_id` của từng bài để tải riêng. API đọc tối đa 20 trang, loại các bài trùng, không công khai hoặc không khả dụng và trả `skipped_tracks`.
- Worker kiểm tra lại từng bài và yêu cầu quyền phát khách từ Suno trước khi tải. Khóa chỉ tồn tại trong tiến trình con. Worker dừng khi nguồn trả 403 hoặc 429.
- Khi cập nhật bản cài cũ, build lại API, worker và cleanup cùng nhau sau khi hàng đợi trống. Kiểm tra `PUBLIC_BASE_URL` để link tải đã ký trỏ tới đúng máy chủ.

Tham khảo giao thức phát nhạc trong [sudodownloader của zarigata](https://github.com/zarigata/sudodownloader/tree/6c12e8d51b198e79014429c912441ad82fb90681) theo giấy phép MIT.

### Tải trực tiếp hoặc tạo job

- Khi `requires_job=false`, dùng ngay `url` từ nguồn. API chỉ đọc thử phần đầu file qua HTTPS không kèm cookie. API loại các URL có dấu hiệu ràng buộc IP, cần header riêng hoặc có chính sách truy cập không xác minh được. URL trực tiếp có thể hết hạn trước `extract_id`.
- Máy chủ không thể xác nhận khả năng truy cập từ mọi IP. Vue tải từ trình duyệt với `credentials: "omit"` và lưu theo `filename`. Nếu CDN chặn CORS hoặc link hết hạn, người dùng có thể mở link nguồn hoặc yêu cầu job cho cùng `format_id`. Khi mở link gốc, CDN và trình duyệt có thể tự đặt tên file.
- Khi `requires_job=true`, gửi `POST /api/v1/jobs`. Worker lấy lại nguồn, ghép hoặc chuyển đổi rồi kiểm tra cả hình lẫn tiếng bằng FFprobe.

Dùng `extract_id` và `format_id` từ cùng kết quả extract. Hai ví dụ dưới đây minh họa cách chọn MP4 720p hoặc MP3 192 kbps.

```json
{"extract_id":"0123456789abcdef0123456789abcdef","action":"download","format_id":"mp4-720"}
```

```json
{"extract_id":"0123456789abcdef0123456789abcdef","action":"download","format_id":"mp3-192"}
```

Nếu có MP3 phát trực tiếp, API ưu tiên `mp3-original` với metadata gốc. Các nguồn cần chuyển đổi có các mức 128, 192, 256 và 320 kbps. Khi có `mp3-192`, ví dụ sau tương đương với job MP3 phía trên.

```json
{"extract_id":"0123456789abcdef0123456789abcdef","action":"convert","output":"mp3","bitrate":192}
```

Liên kết `download_url` đã ký dùng được cho tải trực tiếp, `HEAD` và `Range` mà không cần `Referer`. Khi trang khác nguồn nhúng file qua `<audio>`, `<video>`, `<embed>`, `<object>` hoặc khung, API trả 403 (`embedding_forbidden`) nếu trình duyệt gửi thông tin nhúng qua `Sec-Fetch-Dest`. FastAPI và Nginx đặt `Cross-Origin-Resource-Policy: same-origin` trên file. Giữ header này khi dùng reverse proxy. Người có liên kết hợp lệ vẫn có thể tải file trong thời hạn chữ ký.

### Tốc độ ghép MP4

Mặc định `MP4_VIDEO_MODE=auto`. Worker ưu tiên nguồn H.264 và âm thanh AAC. Khi nguồn là H.264, AV1, VP9 hoặc HEVC, FFmpeg giữ nguyên hình và ghép vào MP4. Nếu tiếng chưa ở dạng AAC, worker chỉ chuyển phần tiếng. Worker chuyển hình sang H.264 nếu codec không được hỗ trợ hoặc bước ghép và kiểm tra MP4 thất bại.

Một số thiết bị cũ có thể không phát được AV1, VP9 hoặc HEVC. Để buộc các job MP4 xuất H.264, đặt `MP4_VIDEO_MODE=h264` trong `.env` rồi chạy `docker compose up -d --no-deps --force-recreate worker` khi worker đã rảnh. Cách này tốn thêm thời gian với nguồn khác H.264, nhất là 4K. Các link trực tiếp vẫn giữ codec gốc.

### Tên file và metadata

Tên có dạng `[vuiz.net] Nghệ sĩ - Tiêu đề [chất lượng].đuôi`, ví dụ `[vuiz.net] Blender - Big Buck Bunny [1080p].mp4` và `[vuiz.net] Blender - Big Buck Bunny [192 kbps].mp3`. API loại ký tự cấm và đặt tên file ở cuối đường dẫn `download_url` để trình quản lý tải xuống nhận được cả tên và phần mở rộng. `Content-Disposition` chứa `filename` dạng ASCII và `filename*` dạng UTF-8 có dấu. Các liên kết cũ chỉ có `{job_id}` vẫn dùng được đến khi hết hạn.

Worker ghi ID3v2.3 cho MP3, gồm tiêu đề, nghệ sĩ, album, nghệ sĩ album, nguồn, ghi chú và ảnh bìa JPEG nhúng. Khi thiếu nghệ sĩ, dùng tên người đăng hoặc dịch vụ. Khi thiếu album, dùng tiêu đề. Ngày, thể loại, số bài, số đĩa, nhạc sĩ, bản quyền và nhà phát hành được điền theo dữ liệu có sẵn. Worker ưu tiên thumbnail của nguồn, tiếp đến ảnh trong file hoặc khung hình video. Nếu chỉ có âm thanh và thiếu ảnh, worker tạo ảnh dạng sóng.

### Kiểm tra kết quả

Đọc `data.status` mỗi 3–5 giây. Các trạng thái đang xử lý gồm `queued`, `extracting`, `downloading`, `processing`. Tiến độ tải dựa trên số byte khi nguồn cung cấp tổng dung lượng. Tiến độ FFmpeg dựa trên thời lượng. Khi `completed`, dùng nguyên `data.result.download_url` và kiểm tra `expires_in`. Dừng kiểm tra khi `failed`, `cancelled` hoặc `expired`.

Khi FFmpeg chạy, `data.processing_mode` cho biết cách xử lý. Khi hoàn tất, `data.result` chứa `processing_mode`, `audio_codec`, `video_codec` (với MP4) và `processing_seconds`. Thời gian này tính từ sau khi tải xong đến khi kiểm tra xong file đầu ra, gồm cả bước ghi metadata cho MP3.

| `processing_mode` | Thao tác |
|---|---|
| `remux` | Ghép MP4, giữ nguyên cả hình và tiếng |
| `encode_audio` | Giữ hình và chuyển tiếng sang AAC |
| `encode_video` | Mã hóa hình sang H.264 và chuyển tiếng sang AAC nếu cần |
| `mp3` | Xuất MP3 kèm metadata và ảnh bìa |

Job trùng cùng phiên và thông số trong lúc đang chạy sẽ trả lại ID cũ. Sau khi file hết hạn, trạng thái còn được giữ thêm khoảng 10 phút. API trả 404 nếu job không tồn tại hoặc thuộc phiên khác, 410 nếu extract hoặc file đã hết hạn, 429 khi hết chỗ trong hàng đợi. Khi worker gặp lỗi tạm thời `source_unavailable`, nó thử lấy lại nguồn trong thời hạn của job. Lỗi bị giới hạn hoặc bị từ chối truy cập cần được xử lý theo trạng thái nguồn.

## Vận hành

- Nginx chỉ lắng nghe trên `127.0.0.1:8080` theo mặc định. Trên máy chủ thật, đặt `PUBLIC_BASE_URL=https://getlink.vuiz.net`, `DOCS_ENABLED=false` và cấu hình reverse proxy HTTPS tới Nginx. Chỉ cần công khai đường dẫn tải file đã ký nếu Laravel dùng mạng nội bộ.
- FastAPI và worker chạy bằng user riêng. Redis dùng AOF, volume `queue` và không mở cổng ra host. Nginx chỉ đọc volume `media`. Không chia sẻ Redis chứa hàng đợi với client bên ngoài.
- Mặc định extract được cache tối đa 5 phút. Mã extract hợp lệ 30 phút. File hoàn tất có hạn 60 phút, được dọn mỗi 5 phút. Job có thời hạn 30 phút, tối đa 3 job đang hoạt động mỗi phiên. Xem [.env.example](.env.example) để chỉnh giới hạn.
- Mỗi file tối đa 1 GiB, thời lượng 2 giờ, độ cao 2160 px. Worker dừng khi dung lượng đĩa trống xuống dưới 512 MiB. Cần dự phòng chỗ cho cả đầu vào và file xuất.
- Theo dõi bằng `docker compose logs --tail=100 api worker cleanup`. Tăng số worker trên cùng máy bằng `docker compose up -d --scale worker=2`. Mỗi worker xử lý một job.
- Trước khi cập nhật, kiểm tra `GET /api/v1/stats`. Khi dừng hoặc thay container, Docker chờ worker hoàn tất job đang chạy trong tối đa `JOB_TIMEOUT` giây. Giữ WSL hoạt động đến khi hoàn tất. Nếu tiến trình bị tắt đột ngột, RQ có thể đánh dấu job bị gián đoạn là thất bại.
- Dừng bằng `docker compose down`. Giữ các volume nếu muốn giữ dữ liệu đang còn hạn.

### Tự động triển khai lên VPS bằng GitHub Actions

[Deploy GetLink](.github/workflows/deploy.yml) chạy khi push lên `main`. CI kiểm tra Bash, Docker Compose, Ruff, pytest và build image production. Sau khi CI đạt, runner gửi [script triển khai](scripts/deploy.sh) qua SSH. VPS tự lấy đúng commit đã kiểm thử từ `origin/main` và build image tại chỗ.

**Chuẩn bị một lần**

VPS cần có bản cài đang chạy trong `~/App/getlink.vuiz.net`, nhánh `main` sạch và file `.env` riêng. Tài khoản SSH cần đọc được `origin` không cần nhập mật khẩu, dùng được `docker` hoặc `sudo -n docker` và có `flock`. Giữ nguyên khóa Git mà VPS đang dùng để đọc GitHub.

Trong [Settings → Secrets and variables → Actions](https://github.com/NamBZ/getlink.vuiz.net/settings/secrets/actions) của repo backend, thêm các **Repository secrets** sau trước khi push workflow lên `main`.

| Tên | Giá trị |
|---|---|
| `HOST` | IP hoặc tên miền SSH của VPS |
| `USERNAME` | Tài khoản sở hữu thư mục deploy, ví dụ `nampt` |
| `PRIVATE_KEY` | Toàn bộ private key OpenSSH riêng cho GitHub Actions, gồm cả dòng đầu và cuối |
| `SSH_KNOWN_HOSTS` | Dòng đầy đủ trong `known_hosts` ứng với máy chủ đã xác minh, gồm tên host, loại khóa và public key |
| `PORT` | Cổng SSH, mặc định `22`. Cổng HTTP của GetLink vẫn do `.env` trên VPS quy định |

Nếu chưa có khóa riêng cho Actions, dùng PowerShell trên máy đã xác minh khóa máy chủ. Thay giá trị `$server` bằng đúng `HOST`. Ví dụ này dùng cổng 22. Nhấn Enter hai lần khi tạo khóa để runner có thể dùng khóa không cần nhập mật khẩu.

```powershell
$server = 'your-vps-host'
$key = "$HOME\.ssh\getlink_actions"
ssh-keygen -t ed25519 -f $key -C 'getlink-actions'
$publicKey = (Get-Content -Raw "$key.pub").Trim()
ssh "nampt@$server" "umask 077 && mkdir -p ~/.ssh && echo 'restrict $publicKey' >> ~/.ssh/authorized_keys"
ssh -o IdentitiesOnly=yes -i $key "nampt@$server" 'cd ~/App/getlink.vuiz.net && git ls-remote --exit-code origin refs/heads/main'

# Sao chép vào PRIVATE_KEY và lưu secret trước khi chạy lệnh tiếp theo.
Get-Content -Raw $key | Set-Clipboard

# Sao chép vào SSH_KNOWN_HOSTS sau khi đối chiếu fingerprint với VPS.
ssh-keygen -F $server -l
ssh-keygen -F $server | Where-Object { $_ -match ' ssh-ed25519 ' } | Set-Clipboard
```

Nếu dùng cổng khác, thêm `-p <cổng>` khi kết nối SSH và tra `ssh-keygen -F "[tên-máy]:cổng"`. Chỉ dùng khóa máy chủ đã xác minh. Không đưa private key hay nội dung `.env` vào Git.

**Kiểm tra và khôi phục**

- Trong **Actions → Deploy GetLink → Run workflow**, chọn `main`. Giữ `check_only` để kiểm tra SSH, quyền đọc Git, Compose, API qua Nginx, Redis và worker mà không cập nhật VPS. Bỏ chọn để triển khai lại bản mới nhất. Push lên `main` luôn tự triển khai sau khi CI đạt.
- Workflow bỏ qua commit đã bị thay thế. Script chỉ cập nhật theo kiểu fast-forward, giữ số worker đang chạy (tối thiểu một), dùng lại `.env` và các volume. API có thể gián đoạn ngắn khi thay container. Worker có thời gian hoàn tất job theo `JOB_TIMEOUT`.
- Khi build, khởi động hoặc kiểm tra sức khỏe thất bại, script thử khôi phục commit và image cũ, đồng thời báo lỗi trên GitHub. Nếu có thay đổi cục bộ trong lúc chạy, script dừng để tránh ghi đè. Khi cần kiểm tra, chạy `sudo -n docker compose ps` và `sudo -n docker compose logs --tail=100 api worker nginx` tại thư mục dự án trên VPS. Để hoàn tác một bản đã triển khai thành công, dùng `git revert` và push commit sửa lỗi lên `main`.

### Cập nhật yt-dlp tự động

Với bản cài hiện có, khi hàng đợi đã rảnh, chạy `docker compose up -d --build --wait` một lần để thêm dịch vụ `ytdlp-update` và gắn volume `ytdlp` cho API và worker. Nếu đang chạy nhiều worker, giữ nguyên tham số `--scale worker=...` hoặc file Compose production. Các lần cập nhật yt-dlp tiếp theo diễn ra trong Docker khi cụm đang chạy.

- Mặc định `YTDLP_AUTO_UPDATE=true` và `YTDLP_UPDATE_INTERVAL=86400` (giây, tối thiểu 3600). Dịch vụ kiểm tra PyPI ngay khi khởi động, sau đó mỗi 24 giờ. Khi có lỗi, dịch vụ giữ bản đang dùng và thử lại sau một giờ.
- Chỉ cài bản ổn định mới hơn vào thư mục tạm. Pip lấy gói `yt-dlp[default]` và các phụ thuộc dạng wheel, gồm [bản EJS tương ứng](https://github.com/yt-dlp/yt-dlp/wiki/EJS). Container cập nhật có mạng riêng, không gắn dữ liệu media, không nhận API key hay quyền quản trị Docker.
- Trước khi kích hoạt, dịch vụ kiểm tra phiên bản, nạp các extractor đã khai báo và thử lấy danh sách MP4 có tiếng của Big Buck Bunny trên YouTube. Nếu IP máy chủ không truy cập được video thử, dịch vụ giữ bản cũ. Kiểm tra này chỉ lấy thông tin nguồn. Dùng `scripts/smoke.py` để thử cả chuỗi tải và xử lý.
- API và worker đọc cùng volume ở chế độ chỉ đọc. Mỗi tiến trình lấy nguồn dùng một thư mục phiên bản cố định. Khi nâng cấp, các lựa chọn đã trả về vẫn gắn với phiên bản đã chọn định dạng nếu còn khả dụng. Cache cho yêu cầu mới tách theo phiên bản. Giữ bản đang chạy và bản trước, dọn các thư mục cũ khác sau ít nhất 48 giờ.
- `requirements.txt` vẫn cố định phiên bản dự phòng trong image. FFmpeg, Deno và gói nền của API chỉ thay đổi khi build lại image. `GET /api/v1/stats` trả `data.yt_dlp_version`. Lệnh `pip show` ở Python nền trong container chỉ thấy phiên bản đóng gói sẵn.

Xem trạng thái và nhật ký, hoặc chạy kiểm tra ngay bằng các lệnh sau.

```sh
docker compose exec -T ytdlp-update python -m app.ytdlp_update status
docker compose logs --tail=50 ytdlp-update
docker compose exec -T ytdlp-update python -m app.ytdlp_update once
```

Nếu phát hiện lỗi sau khi đã kích hoạt, lệnh dưới đây quay về bản trước và bỏ qua bản gặp lỗi cho đến khi có bản mới hơn.

```sh
docker compose exec -T ytdlp-update python -m app.ytdlp_update rollback
```

Để tạm dừng kiểm tra tự động mà vẫn dùng phiên bản hiện tại, đặt `YTDLP_AUTO_UPDATE=false` trong `.env` rồi chạy `docker compose up -d --no-deps ytdlp-update`. Cũng dùng lệnh này khi đổi chu kỳ hoặc bật lại. Trong production, thêm `-f docker-compose.yml -f compose.production.yaml` ngay sau `docker compose` nếu đang dùng cả hai file.

## Kiểm thử

Bộ test kiểm tra URL từng dịch vụ, điều kiện tải trực tiếp, định dạng đầu ra, metadata và ảnh bìa, Redis giả lập với RQ, xác thực phiên, hủy job, giới hạn, chữ ký, dọn file và xử lý FFmpeg thật trên dữ liệu tự tạo.

```sh
docker build --target test -t vuiz-getlink:test .
docker run --rm --network none vuiz-getlink:test
```

Khi dịch vụ đã chạy, dùng Python có `python-dotenv` để thử cả chuỗi trên phim mở [Big Buck Bunny](https://www.youtube.com/watch?v=YE7VzlLtp-4) của Blender Foundation. Script chọn một MP4 và một MP3, theo dõi job cần thiết rồi kiểm tra tên file và yêu cầu Range qua Nginx.

```powershell
.\.venv\Scripts\python.exe scripts\smoke.py
```
