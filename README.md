# Linh Lung Bot (V7 — Patched, Sprint 2–3)

Hệ thống Discord bot đa nhân vật (**Jessica**, **AYin**, **Linh Lung**) tích hợp AI Google Gemini, cơ sở dữ liệu SQLite (chế độ WAL, Schema v14 — 29 bảng + FTS5 knowledge_fts từ v13), hệ thống kinh tế ảo, chứng khoán, việc làm, minigame tương tác và đồng bộ Google Drive.

## Cập nhật nổi bật ở bản V7 Patch (Sprint 2)

- Đồng bộ thời gian hồi (**CD**) việc làm công ty (`swork`) về **1 phút (`60s`)** cho cả 7 tập đoàn và bổ sung `swork` vào lệnh `scd`.
- Nâng cấp UX 2 bước (tin nhắn trạng thái chờ `đang ... hăng hái...` rồi tự **chỉnh sửa** thành kết quả gọn với subtext `-#`) cho 4 lệnh: `scauca`, `sdaomo`, `ssanthu`, `schatcay`.
- Chuẩn hóa CI (`.github/workflows/ci.yml`): chặn cứng `py_compile`, `ruff E9/F821/F822/F823` và `unittest`; chạy báo cáo không chặn (`continue-on-error: true`) cho `ruff E,F,W` toàn phần và `mypy` cho tới khi dọn xong nợ style/type; bổ sung `.gitignore` loại `chat_logs/*.log` & bộ đệm.
- Chuyển phép tính lãi kép ngân hàng (`community_bank.py`) và nhân thưởng (`economy_router.py`) sang `Decimal(..., ROUND_HALF_UP)`.


## Cấu trúc thư mục (v8 — Organized Packages)

- `main.py` — điểm khởi chạy đa bot (`python3 main.py`).
- `shared/` — tầng đáy thuần (`config.py`, `logger_setup.py`, `game_constants.py`, `runtime_hooks.py`) đảm bảo DAG 0 cạnh vòng.
- `core/` — cấu hình (`config.py`), logging, AI (`ai_engine.py`, `memory_engine.py`, `thinking_engine.py`), `bot.py`, `commands.py`.
- `economy/` — ví đa tiền tệ (`economy_plus.py`), router (`economy_router.py`), chứng khoán (`stock_ui.py`), việc làm (`job_ui.py`), ngân hàng (`community_bank.py`).
- `community/` — hoạt động, bảng xếp hạng, minigame, thu thập, UI lưu phái, tra cứu Kỳ Ngộ / Nhân Gian.
- `services/` — SQLite (`db_core.py`), scheduler, xử lý kênh (`channel_handlers.py`), lọc & chống trùng lặp biểu cảm (`media_extractor.py`), giám sát sức khỏe (`health_monitor.py`), biểu đồ chứng khoán tuần (`weekly_stock_chart.py`), đồng bộ Google Drive, sender/webhook, web research, utils.
- `dashboard/` — bảng điều khiển nội bộ chỉ đọc (`app.py`, stdlib `http.server`: `/`, `/health`, `/api/overview`, `/api/search?q=...`, `/chart/<SYM>.png`).
- `data/custom_media/` — phân loại tự động biểu cảm vào `gifs/`, `stickers/`, `memes/`, `icons/` và chỉ mục chống trùng lặp `media_index.json`.

## Cài đặt nhanh

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Điền token Discord và Gemini API key vào .env
```

## Chạy bot & kiểm thử

```bash
# Kiểm thử tự động (unit tests)
python3 -m unittest discover -s tests -p "test_*.py" -v

# Kiểm tra biên dịch cú pháp
python3 -m py_compile main.py core/*.py economy/*.py community/*.py services/*.py scripts/*.py tests/*.py

# Kiểm tra lỗi nghiêm trọng (chặn cứng trong CI)
ruff check . --select E9,F821,F822,F823

# Báo cáo lint & kiểu toàn phần (non-blocking trong CI)
ruff check . --select E,F,W --ignore E501 --statistics
mypy --ignore-missing-imports main.py core/*.py economy/*.py community/*.py services/*.py

# Kiểm tra Gemini API key (tùy chọn)
python3 scripts/test_gemini_keys.py

# Khởi chạy hệ thống multi-bot
python3 main.py
```

## Bảo mật & sao lưu

- Không commit `.env`, `token.json`, `gdrive_credentials_3.json`, `.code_sync_state.json` hoặc `chat_logs/*.log` (đã chặn sẵn trong `.gitignore`).
- Khuyến nghị sao lưu SQLite bằng `db_core.create_db_backup()` trước khi triển khai bản cập nhật mới lên máy chủ production.
- `config.py` tự động quét toàn bộ module `*.py` (`CODE_WATCH_FILES`, loại trừ `test_gemini_keys.py`) và toàn bộ `data/**/*.json` (`DATA_SYNC_FILES`) để đồng bộ sao lưu lên Google Drive.

## Triển khai Docker & Dashboard (Giai đoạn 3)

- `Dockerfile`, `.dockerignore` và `docker-compose.yml` cung cấp cấu hình chạy `linhlung-bot`, vòng lặp sao lưu DB định kỳ 6 giờ (`backup`), và dịch vụ `dashboard` tùy chọn dưới `profiles: ["dashboard"]`.
- Dịch vụ `dashboard` mặc định chỉ bind nội bộ **`127.0.0.1:8080:8080`** (chỉ đọc, chưa bật auth token). Không mở cổng `0.0.0.0:8080` công khai nếu chưa đặt reverse proxy xác thực.
- Biến môi trường tùy chọn cho Giai đoạn 3 trong `.env.example`: `BACKUP_DIR`, `HEALTH_MAX_RAM_MB=512`, `HEALTH_ALERT_WEBHOOK_URL`.
