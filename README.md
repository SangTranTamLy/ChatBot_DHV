# DHV Admissions Chatbot

> Trợ lý hỏi đáp tuyển sinh Trường Đại học Hùng Vương TP.HCM (DHV), tra cứu trên bộ tài liệu tuyển sinh đã được kiểm tra nguồn.

Ứng dụng cung cấp giao diện trò chuyện bằng Streamlit. Pipeline kết hợp tìm kiếm từ khóa, tìm kiếm ngữ nghĩa và dữ kiện có cấu trúc; câu trả lời được tạo từ bằng chứng truy xuất, kèm nguồn khi có. Ollama chạy mô hình ngôn ngữ trên máy được cấu hình. Supabase là tùy chọn cho đăng ký, đăng nhập và hồ sơ người dùng.

**Mục lục:** [Tổng quan](#tổng-quan) · [Tính năng](#tính-năng) · [Kiến trúc](#luồng-xử-lý) · [Cài đặt](#cài-đặt-và-chạy) · [Cấu hình](#cấu-hình) · [Dữ liệu và đánh giá](#dữ-liệu-và-đánh-giá) · [Kiểm thử](#kiểm-thử) · [Cấu trúc](#cấu-trúc-dự-án) · [Giới hạn](#giới-hạn-và-bảo-mật)

---

## Tổng quan

Đây là đồ án chatbot hỗ trợ tra cứu thông tin tuyển sinh DHV. Các chủ đề hiện có trong kho dữ liệu gồm:

- Ngành và chương trình đào tạo.
- Phương thức, điều kiện, ngưỡng nhận hồ sơ và điểm trúng tuyển.
- Học phí, khoản thu và học bổng.
- Lịch tuyển sinh, hồ sơ và thủ tục nhập học.
- Một số thông tin chung và kênh liên hệ của trường.

Chatbot giới hạn câu hỏi trong phạm vi DHV. Khi không tìm thấy bằng chứng thích hợp, hệ thống có thể yêu cầu làm rõ hoặc báo chưa có dữ liệu.

## Tính năng

- **Tra cứu có nguồn:** kết hợp BM25, vector search và dữ liệu có cấu trúc để tìm đoạn tài liệu liên quan.
- **Câu trả lời có kiểm tra:** lọc bằng chứng đã xác minh, dùng bộ định dạng theo miền tuyển sinh và kiểm tra đầu ra trước khi hiển thị.
- **Hiểu hội thoại:** giữ trạng thái câu hỏi và lịch sử để xử lý câu hỏi tiếp nối; có thể bóc tách câu hỏi nhiều ý.
- **Thông tin tuyển sinh chuyên biệt:** định dạng riêng cho học phí, ngành, học bổng, phương thức xét tuyển và các loại điểm.
- **Chạy mô hình cục bộ:** Ollama phục vụ sinh câu trả lời; embedding dùng Sentence Transformers hoặc Ollama tùy cấu hình.
- **Tài khoản tùy chọn:** Supabase Auth hỗ trợ đăng ký, đăng nhập, hồ sơ và khôi phục mật khẩu. Có thể dùng chatbot ở chế độ khách khi chưa cấu hình Supabase.

## Luồng xử lý

```mermaid
flowchart LR
    A[PDF tuyển sinh DHV] --> B[Trích xuất và chuẩn hóa]
    B --> C[JSON có cấu trúc]
    C --> D[(ChromaDB)]
    U[Người dùng] --> UI[Streamlit]
    UI --> S[Phân tích câu hỏi và ngữ cảnh]
    S --> R[Tìm kiếm từ khóa, vector và dữ kiện]
    D --> R
    R --> E[Lọc bằng chứng]
    E --> G[Tạo hoặc định dạng câu trả lời]
    G --> V[Kiểm tra đầu ra và nguồn]
    V --> UI
```

Với các câu hỏi có đáp án xác định trong dữ liệu, hệ thống có thể trả lời bằng bộ định dạng chuyên biệt. Những câu cần diễn đạt tự nhiên được chuyển qua mô hình Ollama theo cấu hình.

## Công nghệ

| Thành phần | Công nghệ |
|---|---|
| Giao diện | Streamlit |
| Sinh câu trả lời | Ollama |
| Vector store | ChromaDB |
| Embedding | Sentence Transformers hoặc Ollama |
| Phân tích PDF | PyMuPDF, pypdf và OCR dự phòng |
| Tài khoản | Supabase Auth (tùy chọn) |
| Kiểm thử | pytest |

Python được hỗ trợ từ **3.11 đến 3.13**; dự án khuyến nghị Python 3.11. Phiên bản thư viện đã khóa trong `requirements.lock`.

## Cài đặt và chạy

### Yêu cầu

- Python 3.11–3.13.
- Git.
- Ollama để chạy mô hình sinh câu trả lời.
- Kết nối internet trong lần cài đặt đầu để tải thư viện và mô hình. Mô hình có thể cần vài GB dung lượng.

### Cài nhanh trên Windows

Cài Ollama từ [ollama.com](https://ollama.com/), mở Ollama để khởi động dịch vụ, sau đó chạy trong PowerShell:

```powershell
git clone https://github.com/SangTranTamLy/ChatBot_DHV.git
Set-Location ChatBot_DHV
py -3.11 scripts/setup_project.py --download-models
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Lệnh setup tạo môi trường ảo, cài dependencies đã khóa, tạo `.env` nếu chưa có, chuẩn bị model/tokenizer, xây index Chroma cục bộ và chạy chẩn đoán. File `.env` hiện có sẽ được giữ nguyên. Sau khi Streamlit khởi chạy, mở địa chỉ hiển thị trong terminal — mặc định là `http://127.0.0.1:8501`.

Nếu các model đã được tải và cache trên máy, bỏ `--download-models`:

```powershell
py -3.11 scripts/setup_project.py
```

### macOS và Linux

```bash
git clone https://github.com/SangTranTamLy/ChatBot_DHV.git
cd ChatBot_DHV
python3.11 scripts/setup_project.py --download-models
.venv/bin/python -m streamlit run app.py
```

### Cài thủ công

```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS/Linux:        source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.lock
python -m pip install -e . --no-deps
```

Tạo `.env` một lần từ mẫu:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Trên macOS/Linux:

```bash
if [ ! -f .env ]; then cp .env.example .env; fi
```

Cài và khởi động Ollama, tải model chat theo `OLLAMA_MODEL` trong `.env`, sau đó chuẩn bị model/tokenizer và index. Với cấu hình mẫu:

```bash
ollama pull qwen2.5:7b-instruct-q4_0
python -m src.ingestion.prepare_models --download-huggingface
python -m src.ingestion.build_vector_db --all-years
python -m src.diagnostics --runtime
python -m streamlit run app.py
```

`prepare_models` chỉ tải tài nguyên Hugging Face khi có `--download-huggingface`. Nếu embedding dùng Ollama, tải model embedding theo cấu hình bằng `ollama pull <model>`. Hãy đóng các tiến trình chatbot đang dùng Chroma trước khi dựng lại index.

## Cấu hình

Các thiết lập nằm trong `.env`. Những giá trị mặc định trong `.env.example`:

| Biến | Giá trị mẫu | Ý nghĩa |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama server |
| `OLLAMA_MODEL` | `qwen2.5:7b-instruct-q4_0` | Mô hình sinh câu trả lời |
| `OLLAMA_TIMEOUT_SECONDS` | `180` | Thời gian chờ Ollama |
| `OLLAMA_NUM_CTX` | `16384` | Context gửi tới Ollama |
| `EMBEDDING_BACKEND` | `sentence-transformers` | Backend embedding: `sentence-transformers` hoặc `ollama` |
| `EMBEDDING_MODEL` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | Model embedding đang chọn |
| `CHUNK_TOKENIZER_MODEL` | `BAAI/bge-m3` | Tokenizer dùng khi chia tài liệu |
| `CHROMA_PERSIST_DIR` | `storage/chroma_db` | Index cục bộ |
| `CHROMA_COLLECTION` | `dhv_admissions_2026` | Collection Chroma |
| `TARGET_YEAR` | `2026` | Năm tuyển sinh mặc định |
| `RETRIEVER_TOP_K` | `4` | Số kết quả truy xuất |
| `SUPABASE_URL` | để trống | URL dự án Supabase |
| `SUPABASE_PUBLISHABLE_KEY` | để trống | Publishable key cho xác thực |

`EMBEDDING_MODEL` được ưu tiên khi đặt. Nếu đổi backend hoặc model embedding, cần xây lại index bằng đúng cấu hình đó; index ghi metadata backend/model để phát hiện sai lệch. Xem `.env.example` và [src/config/settings.py](src/config/settings.py) để biết thêm các biến và giá trị tương thích.

### Supabase (tùy chọn)

Để bật tài khoản, cấu hình `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, áp dụng migration [`20261024000000_create_profiles.sql`](supabase/migrations/20261024000000_create_profiles.sql) trong SQL Editor của Supabase và thêm URL khôi phục mật khẩu vào Redirect URLs. Giá trị mặc định là `http://localhost:8501/?auth=recovery`; khi triển khai ra ngoài máy cá nhân, dùng HTTPS và cấu hình redirect tương ứng.

> Không đặt service-role key hoặc secret key trong `.env` của ứng dụng. Chỉ dùng publishable key (hoặc anon key tương thích).

## Dữ liệu và đánh giá

### Kho dữ liệu

- `data/raw/` lưu PDF tuyển sinh cùng `manifest.json`, URL nguồn và SHA-256.
- `data/processed/` chứa JSON có cấu trúc được trích xuất từ PDF.
- `storage/chroma_db/` là index được dựng cục bộ theo cấu hình embedding.
- `chroma_db/` trong repo là index tham khảo cũ; cấu hình mẫu hiện tại dùng `storage/chroma_db/`.

Nguồn được đưa vào pipeline phải thuộc miền chính thức của DHV và được đánh dấu xác minh trong manifest. Có thể kiểm tra tính nhất quán dữ liệu và index bằng:

```bash
python -m src.diagnostics
python -m src.diagnostics --runtime
```

`--runtime` bổ sung kiểm tra model/tokenizer và kết nối Ollama.

### Dữ liệu intent và câu hỏi đánh giá

- `data/intent/` chứa ví dụ gán nhãn để huấn luyện bộ phân loại intent cục bộ: `python -m src.chatbot.train_intent_model`.
- `data/training/response_examples.jsonl` chứa ví dụ hỗ trợ cách diễn đạt; không thay thế bằng chứng truy xuất.
- `data/evaluation/` lưu bộ Q&A canonical do người dùng cung cấp và tài liệu audit. Bộ này phục vụ kiểm tra/regression, không dùng để fine-tune Qwen. Xem [data/evaluation/README.md](data/evaluation/README.md).
- `evaluation/review_200/` là bộ kiểm tra theo sáu chủ đề, gồm 160 dev và 40 holdout. Xem [evaluation/README.md](evaluation/README.md) để biết cách hiểu các chỉ số và giới hạn benchmark.

Chạy đánh giá offline mặc định:

```bash
python -m evaluation.run_evaluation --split all
```

Các backend khác:

```bash
# Kiểm tra retriever Chroma, không gọi Ollama
python -m evaluation.run_evaluation --backend chroma --strict

# Chạy với Chroma và Ollama đã cấu hình
python -m evaluation.run_evaluation --backend live --strict --output reports/review_200_live.json
```

`offline` dùng retriever và bộ sinh thay thế để kiểm tra hợp đồng đánh giá; nó không đo chất lượng câu trả lời của Qwen. Kết quả được sinh vào `reports/` và không commit.

## Kiểm thử

```bash
python -m pytest tests -q
```

Chạy một nhóm kiểm thử cụ thể bằng đường dẫn file, ví dụ:

```bash
python -m pytest tests/test_app.py tests/test_ui_auth.py -q
```

## Cấu trúc dự án

```text
app.py                    Giao diện Streamlit và điều hướng
assets/                   CSS giao diện
static/                   Hình ảnh, font và tài nguyên tĩnh
src/chatbot/              Phân tích, điều phối, lập kế hoạch và định dạng câu trả lời
src/retrieval/            Tìm kiếm, hợp nhất thứ hạng và lọc tài liệu
src/ingestion/            Đọc PDF, chuẩn hóa dữ liệu và dựng ChromaDB
src/models/               Kết nối mô hình Ollama
src/config/               Đọc cấu hình ứng dụng
src/ui_auth.py            Giao diện đăng nhập và hồ sơ
src/supabase_auth.py      Tích hợp Supabase Auth
data/raw/                 PDF nguồn và manifest
data/processed/           Dữ liệu có cấu trúc trích xuất từ nguồn
data/intent/              Dữ liệu huấn luyện intent
data/training/            Ví dụ diễn đạt
data/evaluation/          Bộ Q&A và audit dữ liệu
evaluation/               Runner và bộ đánh giá offline
models/                   Model intent đã lưu
scripts/                  Setup, xây dữ liệu và tiện ích kiểm tra
supabase/migrations/      SQL migration hồ sơ và RLS
tests/                    Unit và regression tests
```

## Giới hạn và bảo mật

- Đây là đồ án hỗ trợ tra cứu, không phải hệ thống tư vấn tuyển sinh chính thức. Hãy đối chiếu thông tin quan trọng tại [Cổng tuyển sinh DHV](https://tuyensinh.dhv.edu.vn/).
- Độ chính xác phụ thuộc vào tài liệu đã nạp, chất lượng truy xuất và cấu hình model. Thông báo “chưa có dữ liệu” không khẳng định trường không cung cấp thông tin đó.
- Không nhập CCCD, mật khẩu hoặc thông tin cá nhân nhạy cảm vào câu hỏi.
- Mặc định ứng dụng chỉ lắng nghe trên `127.0.0.1`. Không mở ra mạng công cộng nếu chưa cấu hình xác thực, HTTPS và biện pháp bảo vệ phù hợp.
- `.env`, lịch sử chat cục bộ, index riêng trong `storage/` và báo cáo phát sinh không nên commit. Không đưa secret key lên Git.
