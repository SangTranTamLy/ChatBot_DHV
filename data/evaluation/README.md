# Phase 5 canonical Q&A dataset

Phase 5 hiện chỉ sử dụng dataset do người dùng cung cấp:

`data/evaluation/raw/Nhóm 4_Thu_Thap_Q&A.xlsx`

Workbook có 500 dòng với bốn cột `TT`, `Câu hỏi`, `Trả lời`, `Nguồn`. File
gốc được giữ nguyên. Pipeline chỉ chuyển từng dòng sang JSONL để kiểm tra và
đánh giá; không sinh câu hỏi, không sinh câu trả lời và không trộn dataset cũ.

## File active

- `raw/Nhóm 4_Thu_Thap_Q&A.xlsx`: nguồn canonical, không chỉnh sửa.
- `qa_master_500.jsonl`: 500/500 dòng gốc kèm trường chuẩn hóa độc lập.
- `qa_master_500.lock`: SHA-256 của JSONL active.
- `qa_master_500.audit.json`: kết quả kiểm tra số dòng, ID, trường bắt buộc và trùng lặp.

## Quy tắc

- Không dùng lại `qa_master_1000`, `train_800`, `test_200` hoặc Q&A generated cũ.
- Không tạo split train/test mới khi chưa có yêu cầu chính thức về split.
- `reference_answer` được sao nguyên từ cột `Trả lời`; `source` được sao nguyên từ cột `Nguồn`.
- `normalized.question`, `normalized.reference_answer`, `normalized.source`: Unicode NFC, xuống dòng LF, bỏ ký tự ẩn và khoảng trắng dư. Giữ dấu tiếng Việt, số tiền, dấu thập phân, tên ngành và nội dung thực tế.
- `source_row_sha256` kiểm tra lại bốn ô gốc; audit phát hiện cả sửa đáp án lẫn trường chuẩn hóa không còn khớp. Đường dẫn trong báo cáo là tương đối với repo, không gắn với máy người tạo.
- `source_review` phân biệt 237 nguồn “Tự làm”, 19 tham chiếu tài liệu cũ chưa ánh xạ và 244 URL chính thức. Nguồn URL hợp lệ không đồng nghĩa đáp án đã kiểm chứng. Tất cả tham chiếu vẫn được đánh dấu cần đối chiếu nội dung; không tự sửa số liệu để làm tăng điểm đánh giá.
- Dataset này dùng cho regression/evaluation, không dùng để fine-tune Qwen.

## Tạo lại dataset active

```powershell
python scripts/build_phase5_dataset.py
```

## Chạy audit/evaluation

Audit-only:

```powershell
python scripts/evaluate_phase5.py --skip-e2e
```

Chạy thêm chatbot trên toàn bộ 500 câu:

```powershell
python scripts/evaluate_phase5.py --split canonical
```

Các chỉ số lexical/numeric trong report là proxy để sàng lọc. Semantic
correctness của câu trả lời canonical vẫn cần review nội dung. Lệnh trên dùng
retriever offline và EvidenceEchoLLM, không phải kiểm thử Qwen thật. Bộ gold
theo 6 nhóm chủ đề với nguồn kiểm chứng nằm ở `evaluation/review_200/`;
dùng `python -m evaluation.run_evaluation --dataset-dir evaluation/review_200 --backend live`
để chạy qua index và model đã cấu hình.
