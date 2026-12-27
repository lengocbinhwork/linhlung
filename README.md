# Linh Lung Bot (V7 — Patched, Sprint 2–3)

Hệ thống Discord bot đa nhân vật (**Jessica**, **AYin**, **Linh Lung**) tích hợp AI Google Gemini, cơ sở dữ liệu SQLite (chế độ WAL, Schema v14 — 30 bảng (gồm `schema_migrations`) + bảng ảo FTS5 `knowledge_fts`, 14 chỉ mục), hệ thống kinh tế ảo, chứng khoán, việc làm, minigame tương tác và đồng bộ Google Drive.

## Cập nhật nổi bật ở bản V7 Patch (Sprint 2)

- Đồng bộ thời gian hồi (**CD**) việc làm công ty (`swork`) về **1 phút (`60s`)** cho cả 7 tập đoàn và bổ sung `swork` vào lệnh `scd`.
- Nâng cấp UX 2 bước (tin nhắn trạng thái chờ `đang ... hăng hái...` rồi tự **chỉnh sửa** thành kết quả gọn với subtext `-#`) cho 4 lệnh: `scauca`, `sdaomo`, `ssanthu`, `schatcay`.
- Chuẩn hóa CI (`.github/workflows/ci.yml`): **chặn cứng 100%** (không còn `continue-on-error`) cho `py_compile` (đã gồm `shared/*.py`, `dashboard/*.py`), `ruff E9/F821/F822/F823`, `ruff E,F,W` toàn phần, `mypy` và `unittest`; nợ style/type cũ được ghim có ghi chú trong `pyproject.toml` để chặn mọi lỗi mới; bổ sung `.gitignore` loại `chat_logs/*.log` & bộ đệm.
- Di trú phép tính tiền/lương/lãi/lỗ của `economy/job_ui.py`, `economy/economy_plus.py` sang `Decimal(...)` (chỉ còn `float()` ở ranh giới SQLite, timestamp và lớp vẽ biểu đồ); kèm test biên làm tròn `tests/test_decimal_money.py`.
- Chuyển phép tính lãi kép ngân hàng (`community_bank.py`) và nhân thưởng (`economy_router.py`) sang `Decimal(..., ROUND_HALF_UP)`.


## Cập nhật Giai đoạn 2 & 3 (V15)

- **Tách hàm lớn**: `core/bot_message_service.py::process_bot_message` (401 dòng) → pipeline 6 chặng, hàm dài nhất còn **70 dòng**; `services/channel_handlers.py::_handle_media_contribution` (249) → `_MediaIngestState` + 6 helper < 90 dòng; `economy/economy_router.py::handle_economy_plus_command` (246) → 5 nhóm lệnh độc lập; `core/commands.py::handle_admin_commands` (215) → 4 nhóm `_admin_*_commands`. Thêm `tests/test_bot_message_pipeline.py` (4 test định tuyến on_message) và `tests/test_narrow_exceptions.py`.
- **Thu hẹp bắt lỗi**: 97 → **30** khối `except Exception` (−69%), dùng nhóm cụ thể trong `shared/errors.py` (`DB_ERRORS`, `DB_IO_ERRORS`, `NET_ERRORS`, `JSON_ERRORS`, `DISCORD_ERRORS`, `DISCORD_VIEW_ERRORS`). Các khối còn rộng chỉ nằm ở ranh giới vòng lặp giám sát / SDK Gemini (không có base exception ổn định). Test ratchet chốt ngưỡng ≤ 30 (số đo hiện tại: 30).
- **Dashboard ghi có xác thực**: `POST /api/admin/shop`, `POST /api/admin/stickers/approve`, `POST /api/admin/restore`, `GET /api/admin/stickers`; bắt buộc `DASHBOARD_ADMIN_TOKEN` (header `X-Admin-Token` hoặc Bearer) và chỉ bind loopback (trừ khi đặt `DASHBOARD_ALLOW_ANY_BIND=1` cho container đã map cổng `127.0.0.1:8080`).
- **Drill triển khai**: thêm healthcheck cho `dashboard` trong `docker-compose.yml`, test cấu hình compose/volume/loopback (`tests/test_docker_compose.py`), test cảnh báo RAM/bot lỗi qua webhook (`tests/test_health_alerts.py`), và đã chạy thử `scripts/backup_split.py`, `scripts/optimize_gifs.py --dry-run` cùng healthcheck/dashboard ở chế độ tiến trình thật.

## Quản trị tiền tệ & Bảng Điều Khiển Admin (v62)

- **5 loại tiền tệ thống nhất** (`shared/currency.py`): `np` Ngân phiếu → `balance`, `xu` Xu → `tickets`, `vnk` Văn ngọc khóa → `orbs`, `vnm` Văn ngọc mây → `rubies`, `vnn` Văn ngọc nạp → `kct`. Tên cột SQLite **giữ nguyên 100%**.
- **Lệnh gõ tay**: `sadmintien <+|-> @tên <số> <np|xu|vnk|vnm|vnn> [lý do]` và `sadminquall <số> <np|xu|vnk|vnm|vnn> [lý do]` (phát quà all, tự bỏ tài khoản bot). Hai lệnh cũ `scongxu` / `struxu` / `sadminxu` vẫn hoạt động.
- **Nguyên tử & an toàn**: `admin_adjust_currency()` / `admin_gift_all()` trong `economy/economy_plus.py` chạy trong một transaction SQLite, không cho số dư âm, đồng bộ `game_stats.tickets` khi là Xu, ghi `game_transactions`, và ghi audit `audit_logs` + kênh `BOT_LOG_CHANNEL_ID`.
- **Bảng Điều Khiển Admin** (`core/admin_panel.py`): Persistent View (`timeout=None`, `custom_id` cố định) đăng tại `ADMIN_CMD_CHANNEL_ID`, tự ghim, làm mới bằng cách **edit** tin cũ (state ở `data/admin_panel_state.json`), mọi phản hồi `ephemeral`, chỉ `ADMIN_USER_IDS` điều khiển. Có 4 menu: cộng/trừ 5 tiền tệ (modal), tặng quà all (modal + xác nhận 2 bước), hệ thống & đồng bộ, tri thức & cấu hình.
- **Đăng/làm mới bảng**: slash `/setup_admin_panel` hoặc prefix `ssetupadmin` (bảng cũng tự đăng/ghim lại trong `on_ready`).

## Bảng Giải Trí Đường & Bảng Tra Cứu (v63)

- **Bảng Giải Trí Đường** (`core/game_hub_panel.py`): Persistent View `timeout=None` đăng/ghim tại kênh hóng chuyện (`GOSSIP_CHANNEL_ID`, kênh `Giải trí đường`). Bảng chính 12 nút chia 4 nhóm con: **Hàng ngày** (điểm danh, `svi`, câu cá, đào mỏ, sự kiện), **Việc làm** (7 tập đoàn + nhà của tôi), **Kinh tế** (mua/bán, gửi/rút, vay/trả nợ, tặng xu, chứng khoán), **Minigame** (Tài Xỉu, Bầu Cua, Đèn Giao Thông, Cao Thấp, tung xu, cược nhanh) — cộng `sbxhxu`, `sanxin` và trợ giúp.
- **Bảng Tra Cứu** (`core/lookup_hub_panel.py`): Persistent View tại `LOOKUP_CHANNEL_ID` (nếu chưa đặt thì đăng tại kênh gõ lệnh). Có Kỳ Ngộ/Nhân Gian (lưới bản đồ 20 mục/trang + tra chi tiết), Thành Tựu/Tham Hiểm/Cốt Truyện/Dấu Chân/Phong Vật/Nghề Nghiệp, tri thức, vai trò, hồ sơ, sự kiện, hỏi AI, BXH chat/xu, cổ phiếu, việc làm, từ khóa và trợ giúp.
- **Không nhân bản nghiệp vụ**: nút bấm chạy lại đúng lệnh tiền tố cũ qua `shared/interaction_shim.py` (`PanelMessageShim` + `EphemeralChannel`), nên mọi cooldown/giới hạn/kiểm tra quyền vẫn do handler gốc quyết định.
- **Mọi kết quả đều ephemeral**; bảng con/trang được **sửa tại chỗ** (`response.edit_message`) và không bao giờ ghi đè bảng đã ghim. Nút trên bảng công khai luôn trả về tin ẩn mới.
- **Ngoại lệ công khai duy nhất**: `sanxin` (để người khác bấm nút tặng Ngân phiếu) và tin **thắng lớn/jackpot** (`shared/win_announce.py`, ngưỡng 50.000 Ngân phiếu) — cả hai tự xoá sau 15 phút.
- **Phiên riêng tư**: minigame mở trong “phòng ảo” theo `(kênh, người dùng)` nên nhiều người bấm cùng lúc không giẫm phiên của nhau.
- **Đăng/làm mới bảng**: slash `/setup_game_panel` (mặc định `GOSSIP_CHANNEL_ID`) và `/setup_lookup_panel [kenh]` (mặc định `LOOKUP_CHANNEL_ID`); state ghim ở `data/gamehub_state.json` và `data/lookuphub_state.json`, tự edit + ghim lại trong `on_ready` sau khi restart.
- **Cấu hình**: thêm `LOOKUP_CHANNEL_ID=<id kênh>` vào `.env` (tuỳ chọn — bỏ trống thì `/setup_lookup_panel` dùng kênh hiện tại). `data/channels_config.json` giữ nguyên 13 kênh.

## Sửa lỗi tầng DB & tự động VACUUM (v64)

- **Thời gian ISO**: `community/game_panels.py` ghi `game_rounds.created_at` dạng `YYYY-MM-DD HH:MM:SS` (đồng bộ `community_core.py`), nhờ đó `ORDER BY created_at` trên chỉ mục sắp đúng thứ tự thời gian thật.
- **Hồ sơ thành viên**: `upsert_member_profile()` tra theo `discord_id` trước rồi mới tới `canonical_name` — người đổi tên hiển thị không sinh hồ sơ thứ hai.
- **Suy nghĩ nhân vật**: `append_character_thought()` bỏ qua nếu nội dung trùng bản ghi mới nhất của cùng `char_key` (trả `False`, không ghi thêm).
- **FTS5**: nạp snapshot tri thức lọc trùng theo `source_key` (bỏ 19 dòng lặp); `title`/`content` chuyển sang `UNINDEXED`, chỉ lập chỉ mục `category`, `title_ascii`, `content_ascii` (giữ 2 cột ascii để chuẩn hóa `đ/Đ → d/D`). Bảng FTS5 cũ tự nâng cấp tại chỗ, không rebuild từ bảng `knowledge`.
- **Chỉ mục**: bỏ `idx_short_memory_id`, `idx_audit_logs_id` (dư trên `INTEGER PRIMARY KEY`); thêm `idx_ai_reply_cache_expires`, `idx_stock_holdings_symbol`, `idx_pending_bets_user`.
- **Data migration v2** (`index_and_legacy_data_cleanup_v17_v64`): xóa túi đồ `qty <= 0` và chuẩn hóa `game_rounds.created_at` cũ `DD/MM/YYYY HH:MM:SS` → ISO; idempotent, chạy 1 lần, ghi ở version 2 của `schema_migrations` (version 1 giữ nguyên).
- **Tự động VACUUM**: `db_core.get_db_space_stats()` + `db_core.run_auto_maintenance_vacuum()`; `wal_maintenance_loop` gọi mỗi 24 giờ sau checkpoint `PASSIVE`. DB `auto_vacuum=NONE` chỉ `VACUUM` đúng 1 lần khi freelist ≥ 100 trang và ≥ 30% rồi chuyển `INCREMENTAL`; các lượt sau chỉ `PRAGMA incremental_vacuum(200)`. Mọi lỗi SQLite được nuốt an toàn (trả `"noop"`, bot không sập).

## Cấu trúc thư mục (v8 — Organized Packages)

- `main.py` — điểm khởi chạy đa bot (`python3 main.py`).
- `shared/` — tầng đáy thuần (`config.py`, `logger_setup.py`, `game_constants.py`, `runtime_hooks.py`) đảm bảo DAG 0 cạnh vòng.
- `core/` — cấu hình (`config.py`), logging, AI (`ai_engine.py`, `memory_engine.py`, `thinking_engine.py`), `bot.py`, `commands.py`.
- `economy/` — ví đa tiền tệ (`economy_plus.py`), router (`economy_router.py`), chứng khoán (`stock_ui.py`), việc làm (`job_ui.py`), ngân hàng (`community_bank.py`).
- `community/` — hoạt động, bảng xếp hạng, minigame, thu thập, UI lưu phái, tra cứu Kỳ Ngộ / Nhân Gian.
- `services/` — SQLite (`db_core.py`), scheduler, xử lý kênh (`channel_handlers.py`), lọc & chống trùng lặp biểu cảm (`media_extractor.py`), giám sát sức khỏe (`health_monitor.py`), biểu đồ chứng khoán tuần (`weekly_stock_chart.py`), đồng bộ Google Drive, sender/webhook, web research, utils.
- `dashboard/` — bảng điều khiển nội bộ (`app.py`, stdlib `http.server`): đọc `/`, `/health`, `/api/overview`, `/api/search?q=...`, `/chart/<SYM>.png`; ghi có xác thực `/api/admin/shop`, `/api/admin/stickers/approve`, `/api/admin/restore`, `/api/admin/stickers`.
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
python3 -m py_compile main.py core/*.py economy/*.py community/*.py services/*.py shared/*.py dashboard/*.py scripts/*.py tests/*.py

# Kiểm tra lỗi nghiêm trọng (chặn cứng trong CI)
ruff check . --select E9,F821,F822,F823

# Lint & kiểu toàn phần (chặn cứng trong CI — cấu hình ở pyproject.toml)
ruff check .
mypy --ignore-missing-imports main.py core/*.py economy/*.py community/*.py services/*.py shared/*.py dashboard/*.py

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
- Dịch vụ `dashboard` chỉ publish ra loopback **`127.0.0.1:8080:8080`**; bên trong container bind `0.0.0.0` nhưng phải đặt `DASHBOARD_ALLOW_ANY_BIND=1` (đã cấu hình sẵn trong compose). Không mở `0.0.0.0:8080` công khai nếu chưa có reverse proxy xác thực.
- Thao tác ghi yêu cầu `DASHBOARD_ADMIN_TOKEN` trong `.env`; nếu để trống, toàn bộ `/api/admin/*` trả `403`. Token so sánh constant-time, body giới hạn 64 KiB, sửa `shop_items.json`/`emotion_media.json` theo kiểu ghi nguyên tử (tmp + fsync + `os.replace`), restore snapshot kiểm tra `PRAGMA integrity_check` và cần khởi động lại bot.
- Volume bắt buộc: `./data`, `./backups`, `./chat_logs` (bot); dashboard dùng `./data` + `./backups` (cần quyền ghi để restore).
- Healthcheck: `python3 -m services.health_monitor --check` (bot) và HTTP `/health` (dashboard). Cảnh báo RAM vượt `HEALTH_MAX_RAM_MB` hoặc backup lỗi được gửi tới `HEALTH_ALERT_WEBHOOK_URL`.
- Biến môi trường Giai đoạn 3 trong `.env.example`: `BACKUP_DIR`, `HEALTH_MAX_RAM_MB=512`, `HEALTH_ALERT_WEBHOOK_URL`, `DASHBOARD_ADMIN_TOKEN`, `DASHBOARD_ALLOW_ANY_BIND`.
- Môi trường Termux/Android không có Docker daemon: drill được thực hiện bằng kiểm tra cấu trúc compose + chạy trực tiếp healthcheck/dashboard và test webhook (`tests/test_docker_compose.py`, `tests/test_health_alerts.py`, `tests/test_dashboard_admin.py`).
