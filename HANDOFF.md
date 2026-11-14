# Bàn giao cho người cộng tác

## Người cộng tác đã có repo: pull và chạy

Nếu `git status` có thay đổi đang làm, commit hoặc stash chúng trước khi cập nhật.
Trong thư mục repo, chạy:

```powershell
git status
git switch main
git pull --ff-only origin main
py -3.11 scripts/setup_project.py --download-models
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Trước khi chạy setup, mở Ollama và đối chiếu `.env` với `.env.example` như mục
cấu hình bên dưới. Nếu model đã cache thì bỏ `--download-models`. Setup giữ
nguyên `.env`, cài lại dependency theo lock và dựng index trên máy người nhận.

## Máy mới: clone đầy đủ

Repo: https://github.com/SangTranTamLy/ChatBot_DHV — nhánh `main`.
Clone toàn bộ repo, không chỉ `app.py` hoặc wheel Python. Bản source bao gồm
`src/`, UI/assets/static/fonts, 15 PDF, 15 JSON xử lý, workbook 500 câu,
bộ 200 câu, model intent, SQL migration, tests và dependency lock.

1. Cài **Python 3.11** và **Ollama**, mở Ollama. Cài Git nếu dùng clone/pull.
2. `git clone https://github.com/SangTranTamLy/ChatBot_DHV.git`, rồi mở terminal
   tại thư mục `ChatBot_DHV` có `app.py`.
3. Chạy các lệnh dưới. Lần đầu cần internet để cài thư viện và tải model.

Windows PowerShell:

```powershell
py -3.11 scripts/setup_project.py --download-models
.\.venv\Scripts\python.exe -m streamlit run app.py
```

macOS/Linux:

```bash
python3.11 scripts/setup_project.py --download-models
.venv/bin/python -m streamlit run app.py
```

Mở http://localhost:8501. Script cài dependency lock và package, giữ `.env`
đang có hoặc tạo từ mẫu nếu chưa có, chuẩn bị model, dựng index theo cấu hình,
rồi kiểm tra import/corpus/dataset/index/runtime. Script dừng khi có bước lỗi;
khắc phục thông báo rồi chạy lại. Không tự gửi email hay chạy SQL Supabase.
Chỉ Windows/Python 3.11 đã được kiểm chứng thực tế trong lần bàn giao này;
các lệnh macOS/Linux là hướng dẫn, chưa được kiểm thử trên hai hệ điều hành đó.

## Các cấu hình phải biết

- `.env` riêng, mật khẩu/token, lịch sử chat, `.venv` và model Ollama/Hugging Face
  không nằm trong Git. Không sao chép `.venv` từ máy khác; cài từ lock.
- Mẫu mới dùng `qwen2.5:7b-instruct-q4_0` cho chat; embedding là
  `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, **384 chiều**;
  tokenizer là `BAAI/bge-m3`; index tại **`storage/chroma_db`**.
- `chroma_db/` đã tracked là index tham khảo cũ **768 chiều Ollama/nomic**.
  Không dùng nó với cấu hình mẫu mới. Dữ liệu PDF/JSON đã đủ để dựng lại index;
  không cần xin database runtime hay thư mục segment riêng của máy người khác.
- Đổi embedding, cấu hình chia đoạn hoặc PDF/JSON thì dựng lại index bằng
  `python -m src.ingestion.build_vector_db --all-years` trong môi trường dự án.
  Dừng app trước khi build; không build đồng thời trên cùng đường dẫn index.
- Qwen cần đủ RAM/VRAM trống. Nếu timeout, giảm ứng dụng đang chiếm tài nguyên,
  kiểm tra `OLLAMA_TIMEOUT_SECONDS`; nếu đổi model chat thì cần đánh giá live lại.
  Không hạ `OLLAMA_NUM_CTX` tùy tiện vì prompt có thể bị cắt.
- `.env` đã có **không tự cập nhật** khi pull/setup. Khi chuyển từ bản cũ,
  đối chiếu `.env.example`, cập nhật ba biến embedding/path theo mẫu ở trên,
  giữ cấu hình Supabase riêng, rồi chạy setup. Có thể tiếp tục backend Ollama
  nếu chủ động cấu hình và dựng lại index đúng model.

## Đăng ký/đăng nhập và Supabase

Chat chế độ khách không cần Supabase. Để chạy đầy đủ chức năng tài khoản:

1. Dùng dự án Supabase đã được nhóm cấp quyền hoặc tạo dự án riêng.
2. Điền `SUPABASE_URL` và `SUPABASE_PUBLISHABLE_KEY` vào `.env` trên máy nhận.
   Chia sẻ cấu hình qua kênh riêng; không commit `.env` và không dùng service-role key.
3. Quản trị dự án chạy `supabase/migrations/20261024000000_create_profiles.sql`
   nếu dự án chưa áp dụng migration này. Kiểm tra trước khi chạy lại trên DB có dữ liệu.
4. Bật Email provider, cấu hình xác nhận email và thêm URL recovery
   `http://localhost:8501/?auth=recovery` vào danh sách redirect được phép.
   Nếu đổi host/port, sửa cả Supabase và `SUPABASE_PASSWORD_RECOVERY_REDIRECT_URL`.
5. Kiểm thử đăng ký, xác nhận email, đăng nhập, profile, khôi phục mật khẩu và RLS
   bằng tài khoản kiểm thử trên dự án thực tế. Phần dịch vụ thật này chưa nghiệm thu.

## Kiểm tra trước khi nhận bản hoặc gửi thay đổi

Sau khi kích hoạt `.venv` (hoặc thay `python` bằng đường dẫn Python trong `.venv`):

```bash
python -m pip check
python -m src.diagnostics --runtime
python -m pytest tests -q
python -m evaluation.run_evaluation --strict --output reports/review_200.json
python -m evaluation.run_evaluation --backend chroma --strict --output reports/review_200_chroma.json
```

`offline` dùng bộ sinh thay thế. `chroma` kiểm tra vector index thật, vẫn dùng
bộ sinh thay thế. Hai chế độ này không đo chất lượng Qwen.
Khi có tài nguyên máy để chốt phần live, chạy:

```powershell
$env:RUN_REAL_QWEN_TESTS = "1"
python -m pytest tests/test_qwen_integration.py -q
python -m evaluation.run_evaluation --backend live --strict --output reports/review_200_live.json
```

Kết quả và giới hạn chi tiết nằm trong [VALIDATION.md](VALIDATION.md).
Báo cáo `reports/` là output cục bộ, không được commit; người nhận tạo lại bằng
các lệnh trên. Bộ 200 có đúng 40 ngành, 40 học phí, 30 nhập học, 30 điểm trúng
tuyển, 20 hội thoại, 40 điểm sàn; chia 160 dev/40 holdout. Đây là bộ hồi quy
đã được xem khi sửa lỗi, không phải benchmark độc lập chưa từng xem.

## Ba việc còn mở

1. Chạy lại 200 câu **Qwen thật trên bản cuối**: đã hoãn vì tài nguyên máy.
2. Đối chiếu nội dung **500 đáp án** với nguồn: định dạng đã chuẩn hóa nhưng
   237 dòng “Tự làm”, 19 tài liệu cũ và 244 URL vẫn cần rà soát. Không dùng làm
   gold đã xác minh hoặc fine-tune. Không thay đáp án gốc bằng câu trả lời chatbot.
3. Nghiệm thu **Supabase/email/RLS thật** trên dự án mà nhóm sử dụng.

## Làm việc chung

- Tạo nhánh riêng cho mỗi thay đổi; tránh sửa đồng thời cùng file trên `main`.
- Trước khi cập nhật: `git status`; commit hoặc stash thay đổi đang làm, rồi
  `git pull --ff-only`. Không dùng `reset --hard` để bỏ qua thay đổi của nhau.
- Sau khi pull: đối chiếu `.env.example`, chạy lại setup; nếu model đã cache
  thì bỏ `--download-models`. Không cần sao chép hoặc commit lịch sử chat/index riêng.
- Khi đổi nguồn PDF: cập nhật manifest/hash, tạo lại JSON, dựng lại index,
  đối chiếu gold theo nguồn, rồi chạy các bộ kiểm thử. Điểm sàn, điểm trúng tuyển,
  phương thức và ngành phải được giữ riêng; học phí khác lệ phí xét tuyển.
- Không tuyên bố “Qwen đạt 200/200” dựa trên kết quả offline/Chroma thay thế.
  Không triển khai công khai trước khi cấu hình tài khoản và quyền truy cập phù hợp.
