# DHV Admissions Chatbot

> Trợ lý AI giúp tra cứu thông tin tuyển sinh Trường Đại học Hùng Vương TP.HCM (DHV) từ tài liệu chính thức đã xác minh.

Ứng dụng chạy cục bộ bằng Streamlit, dùng Ollama để tạo câu trả lời và ChromaDB để tìm kiếm tài liệu. Khi không có bằng chứng phù hợp, chatbot được thiết kế để báo chưa có thông tin thay vì tự suy đoán.

**Người nhận code:** xem [HANDOFF.md](HANDOFF.md) để cài máy mới, cập nhật `.env`,
chuẩn bị Supabase và biết các phần nghiệm thu còn chưa chốt.

## Mục lục

- [Tổng quan](#tong-quan)
- [Công nghệ](#cong-nghe)
- [Bắt đầu nhanh](#bat-dau-nhanh)
- [Cấu hình](#cau-hinh)
- [Tài khoản Supabase](#tai-khoan-supabase)
- [Dữ liệu, huấn luyện và đánh giá](#du-lieu-huan-luyen-va-danh-gia)
- [Kiểm thử](#kiem-thu)
- [Cấu trúc dự án](#cau-truc-du-an)
- [Giới hạn và bảo mật](#gioi-han-va-bao-mat)

## Tổng quan

Chatbot hỗ trợ các câu hỏi về:

- Ngành và chương trình đào tạo.
- Phương thức, điều kiện và điểm xét tuyển.
- Học phí, các khoản thu và học bổng.
- Hồ sơ, thủ tục và quyền lợi nhập học.
- Thông tin chung về DHV.

Luồng trả lời kết hợp phân tích câu hỏi, kiểm tra phạm vi, tìm kiếm từ khóa và vector, lọc bằng chứng rồi mới tạo câu trả lời.

## Công nghệ

| Thành phần | Công nghệ |
|---|---|
| Giao diện | Streamlit |
| Mô hình trả lời | Ollama, mặc định trong mẫu là Qwen 2.5 7B |
| Tìm kiếm ngữ nghĩa | ChromaDB và Sentence Transformers |
| Xác thực, hồ sơ và đổi mật khẩu | Supabase Auth và PostgreSQL |
| Kiểm thử | Pytest |

Python `3.11` được khuyến nghị, khớp môi trường Windows đã kiểm chứng; package khai báo Python `3.11–3.13`. Không dùng Python `3.14` cho môi trường này. Phiên bản thư viện đã kiểm chứng được khóa trong `requirements.lock`.

## Bắt đầu nhanh

Máy mới cần cài Python 3.11 và Ollama, mở Ollama rồi chạy từ thư mục gốc repo:

~~~powershell
py -3.11 scripts/setup_project.py --download-models
.\.venv\Scripts\python.exe -m streamlit run app.py
~~~

Trên macOS/Linux, thay lệnh đầu bằng `python3.11 scripts/setup_project.py --download-models`
và lệnh mở app bằng `.venv/bin/python -m streamlit run app.py`.
Script tạo `.venv`, cài lock và package, tạo `.env` nếu chưa có, tải model được
cấu hình, dựng Chroma và chạy diagnostic. `.env` đã tồn tại được giữ nguyên.
Lần đầu cần internet để tải thư viện/model; model có thể tốn vài GB.
Nếu model đã có, bỏ `--download-models`. Dừng app trước khi chạy setup/build.
Các bước thủ công tương đương ở dưới.

### 1. Tạo môi trường Python

Windows PowerShell:

~~~powershell
git clone https://github.com/SangTranTamLy/ChatBot_DHV.git
Set-Location ChatBot_DHV
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.lock
python -m pip install -e . --no-deps
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
~~~

macOS hoặc Linux:

~~~bash
git clone https://github.com/SangTranTamLy/ChatBot_DHV.git
cd ChatBot_DHV
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.lock
python -m pip install -e . --no-deps
if [ ! -f .env ]; then cp .env.example .env; fi
~~~

Nếu PowerShell không cho kích hoạt môi trường, chỉ áp dụng chính sách cho cửa sổ hiện tại:

~~~powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
~~~

### 2. Cài và chạy Ollama

Cài Ollama từ [ollama.com](https://ollama.com/), sau đó tải model khớp với biến `OLLAMA_MODEL` trong file `.env`:

~~~bash
ollama pull qwen2.5:7b-instruct-q4_0
~~~

Ollama thường tự chạy nền. Nếu chưa chạy, mở một terminal riêng và chạy:

~~~bash
ollama serve
~~~

Máy cấu hình thấp có thể đổi OLLAMA_MODEL thành qwen2.5:3b trong .env rồi tải model đó bằng ollama pull qwen2.5:3b.

### 3. Kiểm tra và chuẩn bị embedding/tokenizer

Chạy preflight từ thư mục gốc. Lệnh mặc định chỉ đọc cache model và kiểm tra Ollama; không tự tải model:

~~~bash
python -m src.ingestion.prepare_models
~~~

Nếu dùng Sentence Transformers và tokenizer chưa có trong cache, chủ động tải chúng bằng:

~~~bash
python -m src.ingestion.prepare_models --download-huggingface
~~~

Lệnh trên chỉ bật tải Hugging Face trong tiến trình chuẩn bị. Nếu dùng Ollama làm embedding, tải model theo `EMBEDDING_MODEL` bằng `ollama pull <model>` rồi chạy lại preflight. Chatbot và lệnh build chỉ đọc model đã chuẩn bị; chúng không tự tải model trong lúc chạy. Có thể đặt `CHUNK_TOKENIZER_MODEL` tới tokenizer đã cache sẵn.

### 4. Tạo dữ liệu truy xuất lần đầu

PDF nguồn và manifest có SHA-256 nằm trong data/raw/. Repo kèm JSON đã xử lý (data/processed/).
Mẫu `.env` bàn giao dùng Sentence Transformers 384 chiều và index riêng tại
`storage/chroma_db`; setup dựng index này từ nguồn đã commit. Thư mục `chroma_db/`
đã tracked là index tham khảo cũ Ollama/nomic 768 chiều, không dùng cho cấu hình
mẫu mới. Không ghép SQLite của index này với vector files của index khác.
Sau khi build, kiểm tra trước khi mở app:

~~~bash
python -m src.diagnostics --runtime
~~~

Nếu đổi embedding, dùng index cục bộ riêng: đặt `CHROMA_PERSIST_DIR=storage/chroma_db` trong `.env`, sau đó chạy lệnh build. JSON đã có thì chỉ cần lệnh thứ hai; lệnh đầu dùng khi thay PDF:

~~~bash
python -m src.ingestion.prepare_processed_from_raw
python -m src.ingestion.build_vector_db --all-years --reset
~~~

Lệnh đầu trích xuất và kiểm tra các tài liệu nguồn. Lệnh thứ hai dựng ChromaDB hoàn chỉnh trong thư mục staging, đối chiếu toàn bộ chunk ID/nội dung/metadata và chỉ thay index đang dùng sau khi kiểm tra thành công. Index lưu fingerprint corpus, phiên bản schema/splitter, cấu hình chunk/tokenizer và embedding; `--reset` được giữ để tương thích lệnh cũ. Hãy dừng các tiến trình chatbot đang mở ChromaDB trước khi build. Nếu Windows khóa tệp, lệnh sẽ dừng và giữ lại index cũ. Không chạy lệnh build khi chỉ muốn khởi động ứng dụng.

Nếu chỉ cần năm mặc định, có thể xây collection cho `TARGET_YEAR` bằng:

~~~bash
python -m src.ingestion.build_vector_db --reset
~~~

Mẫu `.env` đặt `TARGET_YEAR=2026`. Dùng `--all-years` để đưa các năm có trong nguồn vào cùng collection; câu hỏi lịch sử nên nêu rõ năm.

### 5. Khởi động ứng dụng

~~~bash
streamlit run app.py
~~~

Mở địa chỉ Streamlit in ra trong terminal, mặc định là http://localhost:8501.
Ứng dụng mặc định chỉ lắng nghe trên máy này (`127.0.0.1`); mỗi câu hỏi chat tối đa 500 ký tự. Không đổi địa chỉ lắng nghe sang `0.0.0.0` nếu chưa cấu hình đăng nhập và bảo vệ mạng cho môi trường triển khai.

## Cấu hình

Sao chép .env.example thành .env rồi chỉnh các giá trị phù hợp với máy. Các biến thường dùng:

| Biến | Giá trị trong mẫu | Mục đích |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Địa chỉ Ollama |
| `OLLAMA_MODEL` | `qwen2.5:7b-instruct-q4_0` | Model tạo câu trả lời |
| `OLLAMA_TIMEOUT_SECONDS` | `180` | Thời gian chờ model |
| `OLLAMA_NUM_CTX` | `16384` | Cửa sổ context gửi cho Ollama; thấp hơn độ dài prompt RAG thì Ollama cắt prompt |
| `EMBEDDING_BACKEND` | `sentence-transformers` | Backend tạo embedding |
| `EMBEDDING_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | Model của backend đang chọn; ưu tiên cao nhất |
| `SENTENCE_TRANSFORMER_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | Biến tương thích cũ, dùng khi chưa đặt `EMBEDDING_MODEL` cho Sentence Transformers |
| `TARGET_YEAR` | `2026` | Năm dữ liệu mặc định |
| `RETRIEVER_TOP_K` | `4` | Số kết quả truy xuất |
| `CHROMA_PERSIST_DIR` | `storage/chroma_db` | Index riêng của máy, dựng từ dữ liệu nguồn |
| `CHROMA_COLLECTION` | `dhv_admissions_2026` | Tên collection |
| `PROCESSED_DATA_DIR` | `data/processed` | Thư mục JSON đã xử lý |
| `CHUNK_TOKENIZER_MODEL` | `BAAI/bge-m3` | Tokenizer local dùng để chia đoạn khi build |
| `SUPABASE_URL` | để trống | URL của dự án Supabase |
| `SUPABASE_PUBLISHABLE_KEY` | để trống | Publishable key dùng cho ứng dụng |
| `SUPABASE_ANON_KEY` | để trống | Tên biến tương thích ngược với anon key |
| `SUPABASE_PASSWORD_RECOVERY_REDIRECT_URL` | `http://localhost:8501/?auth=recovery` | URL quay lại ứng dụng sau khi đặt lại mật khẩu; URL ngoài máy local phải dùng HTTPS |

Nếu dùng Ollama làm embedding thay cho Sentence Transformers, đặt `EMBEDDING_BACKEND=ollama`, đổi `EMBEDDING_MODEL` thành `nomic-embed-text`, tải model bằng `ollama pull nomic-embed-text` và xây lại ChromaDB. `OLLAMA_EMBEDDING_MODEL` và `SENTENCE_TRANSFORMER_MODEL` chỉ là giá trị tương thích cũ; `EMBEDDING_MODEL` được ưu tiên khi có.

Khi build bằng CLI, `--embedding-model` được ưu tiên trước `--sentence-transformer-model`, sau đó mới đến model trong Settings. Build và truy vấn dùng cùng bộ phân giải backend/model; Chroma lưu backend, model và chiều vector để truy vấn dừng với lỗi cấu hình nếu index không khớp.

Chatbot có thể chạy ở chế độ khách khi chưa cấu hình Supabase. Supabase là cần thiết cho đăng ký, đăng nhập, hồ sơ cá nhân và đổi mật khẩu.

## Tài khoản Supabase

### Cấu hình ban đầu

1. Tạo dự án Supabase và điền SUPABASE_URL cùng SUPABASE_PUBLISHABLE_KEY vào .env.
2. Trong Supabase SQL Editor, chạy migration [20261024000000_create_profiles.sql](supabase/migrations/20261024000000_create_profiles.sql) một lần để tạo hồ sơ, trigger và chính sách RLS.
3. Trong Authentication → Sign In / Providers, bật đăng ký Email và mật khẩu. Bản demo cục bộ có thể tắt xác nhận email; trước khi mở cho người dùng bên ngoài, hãy bật xác nhận email và giới hạn tốc độ/CAPTCHA trong Supabase.
4. Trong Authentication → URL Configuration, thêm giá trị của `SUPABASE_PASSWORD_RECOVERY_REDIRECT_URL` vào danh sách Redirect URLs. Mặc định chạy cục bộ là:

   http://localhost:8501/?auth=recovery

Không đưa service-role/secret key vào .env của ứng dụng hoặc mã nguồn. Chỉ dùng publishable key; ứng dụng không cần quyền vượt RLS để thao tác tài khoản thông thường.

### Đăng nhập và khôi phục mật khẩu

Người dùng đăng ký bằng tên, email và mật khẩu; hồ sơ tên được tạo trong public.profiles. Email thuộc Supabase Auth, mật khẩu do Supabase Auth quản lý dưới dạng hash và không được lưu trong bảng hồ sơ.

Luồng quên mật khẩu gửi liên kết qua email. Giao diện luôn dùng cùng một thông báo để không tiết lộ email nào đã đăng ký; email không có tài khoản sẽ không nhận liên kết. Email thử nghiệm có thể bị giới hạn bởi SMTP mặc định của Supabase; xem [hướng dẫn SMTP](https://supabase.com/docs/guides/auth/auth-smtp) nếu cần gửi đến địa chỉ ngoài phạm vi dự án.

## Dữ liệu, huấn luyện và đánh giá

### Nguồn kiến thức

- data/raw/ chứa PDF tuyển sinh DHV và manifest ghi nguồn, năm, trạng thái xác minh.
- data/processed/ chứa JSON được sinh từ PDF, đã commit kèm repo.
- chroma_db/ chứa vector store được xây từ JSON đã kiểm tra.

Chỉ tài liệu được xác minh, thuộc DHV và đáp ứng quy tắc nguồn mới được nạp vào bộ truy xuất.

### Dữ liệu huấn luyện và ví dụ trả lời

- data/intent/samples.jsonl chứa câu hỏi đã gán nhãn để huấn luyện bộ nhận diện intent. Chạy python -m src.chatbot.train_intent_model để sinh lại train/test và model.
- data/training/response_examples.jsonl chứa ví dụ hỗ trợ cách diễn đạt. Các ví dụ này không thay thế bằng chứng truy xuất và không dùng để học thuộc số liệu.
- data/evaluation/qa_master_500.jsonl là bộ 500 câu dùng đánh giá/regression, không phải dữ liệu fine-tune Qwen.

Bộ 500 câu chuẩn hóa xuất phát từ data/evaluation/raw/Nhóm 4_Thu_Thap_Q&A.xlsx. Bản gốc được giữ nguyên; các trường `normalized` chứa văn bản chuẩn hóa và `source_review` ghi tình trạng nguồn. Có 237 dòng “Tự làm”, 19 dòng tham chiếu tài liệu cũ và 244 dòng có URL DHV. Đường dẫn chính thức không tự chứng minh đáp án đúng; không dùng bộ này làm gold đã xác minh hoặc làm dữ liệu fine-tune. Quy trình ở [data/evaluation/README.md](data/evaluation/README.md).

### Đánh giá offline

Lệnh đánh giá mặc định chạy bộ 200 câu trong `evaluation/review_200/`. Bộ 20 câu cũ vẫn có thể chạy riêng bằng `--dataset-dir evaluation`. Chạy báo cáo từ thư mục gốc:

~~~bash
python -m evaluation.run_evaluation --split all
~~~

Bộ 200 câu theo chủ đề (ngành 40, học phí 40, điểm sàn 40, thủ tục nhập học 30, điểm trúng tuyển 30, hội thoại 20) nằm trong evaluation/review_200/, sinh bằng scripts/build_review_200.py:

~~~bash
python -m evaluation.run_evaluation --dataset-dir evaluation/review_200 --strict --output reports/review_200.json
~~~

Bộ 200 có 160 dev / 40 holdout, dẫn chiếu PDF bằng SHA-256, kiểm tra đúng loại điểm và phương thức. 20 ca hội thoại chạy lượt trước qua `ChatService` rồi dùng trạng thái/lịch sử thật cho lượt tiếp theo; một họ hội thoại không bị tách sang hai split. 195 ca có bằng chứng truy xuất, 5 ca kiểm tra ngành không có trong danh mục. Chế độ mặc định là kiểm tra hợp đồng offline bằng bộ sinh thay thế, không đo chất lượng Qwen. Dùng `--backend live` để đo Chroma và Ollama thật; xem [VALIDATION.md](VALIDATION.md).

Dùng `--backend chroma` để kiểm tra index/vector thật với bộ sinh câu trả lời
thay thế, không gọi Ollama. Kết quả này vẫn không phải đánh giá Qwen.
Kết quả đánh giá cục bộ được ghi vào reports/ và không commit.

## Kiểm thử

pytest đã có trong requirements.txt. Chạy unit và regression tests:

~~~bash
python -m pytest tests -q
~~~

Chạy riêng các kiểm thử xác thực Supabase:

~~~bash
python -m pytest tests/test_supabase_auth_service.py tests/test_supabase_http_contract.py tests/test_ui_auth.py -q
~~~

`src/supabase_auth.py` là module xác thực Python; `supabase/migrations/` chỉ chứa SQL, không thay thế SDK `supabase`. Không có import `src.chatbot.browser`/`brower` trong mã nguồn hiện tại; module khởi động nền là `src/chatbot/warmup.py`. `python -m src.diagnostics` kiểm tra import và báo rõ module/gói nào thiếu.

## Cấu trúc dự án

~~~text
app.py                         Giao diện Streamlit và điều hướng
assets/                        CSS giao diện
static/                        Ảnh, font và tài nguyên tĩnh
src/chatbot/                   Phân tích câu hỏi, truy xuất và tạo câu trả lời
src/retrieval/                 Tìm kiếm và lọc bằng chứng
src/ingestion/                 Đọc PDF, tạo JSON và xây ChromaDB
src/models/                    Kết nối Ollama
src/config/                    Đọc cấu hình
src/ui_auth.py                 Giao diện xác thực
src/supabase_auth.py           Tích hợp Supabase Auth
supabase/migrations/            Migration hồ sơ và RLS
data/raw/                       PDF nguồn và manifest
data/processed/                 JSON sinh từ PDF
data/intent/                    Mẫu và nhãn nhận diện intent
data/training/                  Ví dụ diễn đạt
data/evaluation/                Bộ câu hỏi đánh giá
evaluation/                     Công cụ đánh giá offline
models/                         Model intent
scripts/                        Công cụ kiểm tra và đánh giá
tests/                          Unit và regression tests
~~~

## Giới hạn và bảo mật

- Dự án đang trong giai đoạn phát triển; cần đánh giá và cấu hình thêm trước khi dùng production.
- Chatbot chỉ tra cứu dữ liệu DHV đã nạp. Thông tin quan trọng cần đối chiếu các kênh chính thức của trường.
- Không nhập CCCD, mật khẩu, số điện thoại hoặc thông tin cá nhân nhạy cảm vào câu hỏi.
- .env, Supabase secret key, lịch sử hội thoại, index cục bộ trong storage/ và báo cáo riêng không được commit. Index tham khảo trong chroma_db/ hiện được theo dõi trong repo.
- Tắt xác nhận email là lựa chọn cho bản demo, không xác thực quyền sở hữu địa chỉ email.
