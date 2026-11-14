# Kiểm chứng bản sửa nhận xét

## Phạm vi và cách tái hiện

Thực hiện trên Windows, Python 3.11.15. Toàn bộ thay đổi ở bản làm việc cục bộ;
không push, publish hay deploy. Cài từ checkout đầy đủ để có PDF, JSON, tài nguyên
giao diện và model intent; wheel Python riêng không thay thế bộ dữ liệu trong repo.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.lock
.\.venv\Scripts\python.exe -m pip install -e . --no-deps
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe -m src.diagnostics --runtime --output reports/project_health_runtime.json
.\.venv\Scripts\python.exe -m pytest tests -q --junitxml=reports/pytest.xml
.\.venv\Scripts\python.exe -m evaluation.run_evaluation --dataset-dir evaluation/review_200 --strict --output reports/review_200.json
.\.venv\Scripts\python.exe -m evaluation.run_evaluation --backend chroma --strict --output reports/review_200_chroma.json
```

Chế độ `chroma` kiểm tra index/vector thật cùng bộ sinh câu trả lời thay thế,
không gọi Qwen. Kiểm thử Ollama/Qwen thật, tách khỏi kiểm thử offline:

```powershell
$env:RUN_REAL_QWEN_TESTS = "1"
.\.venv\Scripts\python.exe -m pytest tests/test_qwen_integration.py -q
.\.venv\Scripts\python.exe -m evaluation.run_evaluation --dataset-dir evaluation/review_200 --backend live --strict --output reports/review_200_live.json
```

## Đối chiếu nhận xét với sửa đổi

| Nhận xét | Kiểm tra và xử lý |
|---|---|
| Thiếu mã nguồn/data, import không tương ứng | `src.diagnostics` phân tích AST của app/src/scripts/evaluation/tests, kiểm tra module tương đối và module nội bộ; nạp thử các entry point chính. Xác nhận đủ 15 PDF và 15 JSON, kiểm tra SHA-256 và schema. |
| Không kiểm tra được `src.chatbot.browser`/`brower` | Không có import tên này trong checkout. Khởi động nền nằm ở `src/chatbot/warmup.py`; thêm kiểm thử để audit phát hiện thật khi một module nội bộ bị thiếu. |
| Không có `src/supabase` | Module thực tế là `src/supabase_auth.py`; `supabase/migrations/` là SQL. SDK thiếu trong môi trường cũ đã được cài. Luồng xác thực explicit `implicit` khớp bridge callback token, không phụ thuộc mặc định PKCE của SDK. |
| Bộ kiểm thử lỗi | Sửa tương thích Supabase; khóa phiên bản Streamlit đã kiểm thử; thêm pytest config và package tests để không import nhầm package khác. Exception trong evaluator được tính là fail, không bị loại khỏi mẫu số. |
| Bộ holdout chỉ có 4 câu | Bộ cũ 20 câu là smoke test. Bộ đánh giá chính 200 câu gồm dev 160 và holdout 40. |
| 500 câu chưa chuẩn hóa | Giữ nguyên workbook và 4 ô gốc; thêm Unicode NFC, khoảng trắng/xuống dòng chuẩn trong trường `normalized`, kiểm tra hash từng dòng và nguồn. Không tự thay đáp án gốc bằng đáp án chatbot. |
| Điểm sàn khác điểm trúng tuyển | Gold truy xuất phải khớp loại record, phương thức và ngành; test Luật kiểm tra ngưỡng THPT 18 và điểm trúng tuyển THPT 20, lấy từ PDF 03/01 trong corpus. Tra cứu điểm dùng kết quả cấu trúc đã kiểm chứng, không cho mô hình viết lại số; validator chặn gán điểm THPT 15 sang học bạ 18. Năm trong “ĐGNL năm 2026” không còn bị nhận nhầm là điểm cá nhân. |
| Xác định đúng ngành/chương trình | Phân biệt ngành với chương trình thuộc ngành; không gán học phí chung cho ngành ngoài danh mục; điểm giống nhau từ ngành khác không được tính là truy xuất đúng. Giữ bằng chứng ngành từ bảng tổng hợp khi không có bản ghi ngành riêng, sửa câu hỏi tiếp nối bị trả về thiếu dữ liệu. |
| Học phí khác phí bổ sung | Phân biệt tiền học, phí nhập học, học liệu, phí tiếng Anh có điều kiện và lệ phí xét tuyển. Hỏi học phí đợt bổ sung không được trả lời “miễn phí xét tuyển”. Chưa có chính sách học phí riêng theo đợt thì nói rõ giới hạn. |
| ChromaDB không thấy/không chạy | Index repo dùng Ollama/nomic, 768 chiều; máy này dùng Sentence Transformers, 384 chiều. Đã build index cục bộ 173 chunk ở `storage/chroma_db` và chỉnh riêng đường dẫn `.env`. Diagnostic đọc SQLite chỉ đọc và báo mismatch/missing file, không tạo database rỗng. |
| requirements/gói chính chưa đầy đủ | Khai báo `langchain-core`, `httpx`, `numpy`, `packaging`, `sentencepiece`, `Pillow`; bỏ phụ thuộc tổng hợp không dùng; thêm pyproject, CLI `dhv-check`/`dhv-evaluate`, khóa dependency và kiểm tra cài mới trong môi trường sạch. |

## Cấu trúc bộ 200

| Nhóm | Tổng | Dev | Holdout |
|---|---:|---:|---:|
| Ngành/chương trình | 40 | 32 | 8 |
| Học phí | 40 | 32 | 8 |
| Thủ tục nhập học | 30 | 24 | 6 |
| Điểm trúng tuyển | 30 | 24 | 6 |
| Hội thoại hỗn hợp | 20 | 16 | 4 |
| Điểm sàn | 40 | 32 | 8 |
| Tổng | 200 | 160 | 40 |

195 câu có gold truy xuất; 5 câu là ranh giới ngành không có trong danh mục.
20 ca hội thoại thực thi câu mở đầu qua ChatService và truyền câu trả lời, trạng
thái thật sang lượt sau. Họ hội thoại không trùng giữa dev/holdout. Test hồi quy
bổ sung có chuỗi 5 lượt đổi từ học phí sang tổng thu, rồi loại phí tiếng Anh.
Đây là bộ hồi quy cố định đã được xem xét khi sửa lỗi, không phải benchmark
độc lập chưa từng được xem. CLI mặc định chạy 200 câu; bộ 20 câu cũ chạy riêng
bằng `--dataset-dir evaluation`.

## Giới hạn của kết quả

- Đạt kiểm thử không phải cam kết chatbot đúng mọi câu hỏi. Report offline đo
  hợp đồng phrase/status và bằng chứng; `faithfulness` là proxy, không phải giám
  định độc lập mọi phát biểu. Báo cáo live đo model và index đang cấu hình.
  Cả hai chế độ đều dùng bộ định dạng xác định cho tra cứu điểm đã kiểm chứng;
  live chỉ gọi Qwen ở những nhánh cần sinh câu trả lời, không bắt mô hình viết
  lại mọi dữ kiện. Kiểm thử Qwen riêng yêu cầu trace `composed`, không tính
  câu trả lời dự phòng là bằng chứng mô hình đã chạy thành công.
- 500 dòng đều được chuẩn hóa, nhưng chưa thể coi là 500 đáp án gold: 237 nguồn
  “Tự làm”, 19 tài liệu cũ chưa ánh xạ và 244 URL DHV cần đối chiếu nội dung.
  URL chính thức không tự xác nhận mọi câu trả lời. Audit đánh dấu rõ việc này.
- Test Supabase kiểm tra SDK HTTP bằng transport trong bộ nhớ và UI. Không tạo
  tài khoản, gửi email thật hoặc thực thi migration trên dự án Supabase bên ngoài.
- Chuẩn dependency và pytest tham khảo [Python Packaging](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)
  và [pytest](https://pytest.org/en/stable/explanation/goodpractices.html).
  Callback Supabase dựa trên [implicit flow](https://supabase.com/docs/guides/auth/sessions/implicit-flow).

## Kết quả kiểm chứng cục bộ — 14/11/2026

| Kiểm tra | Kết quả | Bằng chứng |
|---|---|---|
| Cài môi trường Python 3.11 mới từ lock + editable package | Thành công; `uv pip check` không phát hiện xung đột | `.qa_tmp/clean-install/` |
| Toàn bộ pytest trên bản source bàn giao, môi trường Python mới | **719 passed, 562 subtests passed**, 1 test Qwen opt-in được bỏ qua theo quyết định hoãn live; 124,34 giây | `reports/handoff_pytest.xml` |
| Qwen trên bản sửa cuối | Chưa xác nhận: model timeout khi GPU gần đầy, RAM còn khoảng 1,3 GB; người dùng đồng ý kiểm thử live sau | `reports/pytest_qwen_resource_limit.xml` |
| Audit nguồn và dữ liệu | 142 file Python; 15 PDF, 15 JSON, 135 record; không thiếu module/corpus | `reports/clean_install_health_final.json` |
| Chroma đang dùng | 173 chunk, 384 chiều, Sentence Transformers; SQLite và các tệp vector đầy đủ | `reports/clean_install_health_final.json` |
| Bộ 200 offline | Intent **200/200**, hợp đồng câu trả lời **200/200**; hit@5 và recall@5 **195/195** | `reports/review_200.json` |
| Truy xuất offline | Precision@5 **0,3344**, MRR **0,9371** | `reports/review_200.json` |
| Bộ 200 với Chroma thật, bộ sinh thay thế | Intent **200/200**, hợp đồng câu trả lời **200/200**; hit@5/recall@5 **195/195**, precision@5 **0,3344**, MRR **0,9414**; không gọi Qwen | `reports/review_200_chroma.json` |
| Bộ 500 chuẩn hóa | 500/500 hợp lệ, hash gốc và lock khớp, không trùng câu hỏi sau chuẩn hóa | `data/evaluation/qa_master_500.audit.json` |
| Chạy 500 câu offline | Không exception; 344 `ok`, 139 `no_data`, 12 `out_of_scope`, 5 `clarification`; không câu trả lời rỗng | `reports/phase5/summary.json` |
| UI chạy thật | Streamlit AppTest không exception; trình duyệt nhận học phí **1.250.000 đồng/tín chỉ** và nguồn đúng | `reports/ui_live_smoke.json`, `reports/ui_browser_smoke.png` |

Token recall của bộ 500 là 0,3157; number recall là 0,7237. Hai chỉ số này chỉ
so văn bản/số với đáp án workbook chưa được kiểm định, không diễn giải thành
độ chính xác thực tế. Báo cáo nằm trong `reports/` cục bộ (được gitignore);
có thể tạo lại bằng các lệnh ở trên. Không gửi email Supabase thật.

Lượt 200 câu Qwen trước bản vá cuối đạt 192/200. Tám lỗi gồm bảy lần mô hình
gán nhầm điểm THPT cho học bạ và một lần loại nhầm bằng chứng ngành trong
hội thoại nối tiếp. Đã sửa nguyên nhân và thêm kiểm thử hồi quy; báo cáo cũ
giữ ở `reports/review_200_live_before_fix.json`. Chưa dùng kết quả đó để
khẳng định bản sửa cuối đạt 200/200 với Qwen. Lượt live chạy lại bị dừng vì
thiếu tài nguyên; đã giải phóng model khỏi GPU và hoãn theo yêu cầu người dùng.

## Kiểm tra khả năng bàn giao qua Git

Đã xuất source từ Git sang thư mục riêng, cài lock và editable package trong
môi trường Python 3.11 mới, tạo `.env` từ mẫu công khai và chạy
`scripts/setup_project.py`. Không sao chép `.env`, lịch sử chat hoặc index của
workspace chính. Cache model có sẵn được dùng lại; không chạy Qwen live.
Setup dựng được 173 chunk, 384 chiều; diagnostic đều PASS. Streamlit khởi động,
health/font/ảnh trả HTTP 200; AppTest trả mã ngành CNTT 7480201, không exception.

Đã sửa lỗi hash dữ liệu thay đổi theo CRLF/LF: generator luôn ghi LF và
`.gitattributes` cố định newline cho dữ liệu kiểm thử. Byte của bộ 500/200 khớp
với blob Git; bộ 500 giữ nguyên 4 ô nguồn mỗi dòng. Đây là sửa đổi phục vụ clone,
pull và tải source trên các máy có cấu hình Git khác nhau.

Người cộng tác làm theo [HANDOFF.md](HANDOFF.md). `.env.example` mới dùng
Sentence Transformers và `storage/chroma_db`; `.env` đang có cần đối chiếu
thủ công khi pull. Mật khẩu/token, virtualenv, lịch sử chat và model cache
không được đưa vào Git.
