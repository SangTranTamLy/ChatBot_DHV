"""Sinh bộ kiểm thử 200 câu theo cơ cấu người chấm đề xuất.

Đáp án (answer_contains) lấy trực tiếp từ dữ liệu đã kiểm chứng trong
``data/processed`` và nội dung PDF gốc, không lấy từ câu trả lời của chatbot.
Chạy: ``python scripts/build_review_200.py`` rồi
``python -m evaluation.run_evaluation --dataset-dir evaluation/review_200``.
"""

from __future__ import annotations

import json
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evaluation" / "review_200"
QUOTA = {"nganh": 40, "hoc_phi": 40, "diem_san": 40, "nhap_hoc": 30, "diem": 30, "hoi_thoai": 20}


def _records(prefix: str) -> list[dict]:
    path = next((ROOT / "data" / "processed").glob(f"*/{prefix}_*.json"))
    return json.loads(path.read_text(encoding="utf-8"))["records"]


def build() -> list[dict]:
    cases: list[dict] = []
    provenance: dict[str, list[dict]] = {}
    manifest = json.loads((ROOT / "data/raw/manifest.json").read_text(encoding="utf-8"))
    for entry in manifest["documents"]:
        path = ROOT / entry["raw_file"]
        provenance.setdefault(entry["category"], []).append({
            "raw_file": entry["raw_file"], "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "source_url": entry["source_url"],
        })

    def add(topic, question, intent, contains, *, category=(), forbidden=(), state=None,
            conversation=(), family_id="", method="", record_type="", retrieval_entities=None):
        # application thresholds are rendered into their own fact category;
        # the source PDF also contains admission methods.
        category = ["nguong_dau_vao" if cat == "phuong_thuc_xet_tuyen" and record_type == "application_threshold" else cat for cat in category]
        cases.append({
            "id": f"rv_{topic}_{sum(c['topic'] == topic for c in cases) + 1:03d}",
            "topic": topic,
            "question": question,
            "state": state or {},
            "expected_intent": intent,
            "expected_status": "ok",
            "expected_category": list(category),
            "expected_entities": {},
            "answer_contains": list(contains),
            "forbidden_claims": list(forbidden),
            "conversation": list(conversation),
            "family_id": family_id,
            "expected_record_types": [record_type] if record_type else [],
            "expected_methods": [method] if method else [],
            "retrieval_entities": retrieval_entities or {},
            "expected_evidence": {
                "contains": list(contains) if category else [],
                "provenance": [source for cat in (category or ["nganh_dao_tao"]) for source in provenance.get("phuong_thuc_xet_tuyen" if cat == "nguong_dau_vao" else cat, [])],
            },
        })

    majors = [r for r in _records("02") if r["record_type"] == "major"]
    names = [m["major_name"] for m in majors]

    # 1. Thông tin ngành (40)
    for m in majors:
        add("nganh", f"Mã ngành {m['major_name']} của DHV là gì?", "HOI_NGANH", [m["major_code"]],
            category=["nganh_dao_tao"])
    for m in [m for m in majors if m.get("programs")][:16]:
        add("nganh", f"Ngành {m['major_name']} có những chương trình đào tạo nào?", "DANH_SACH_CHUONG_TRINH",
            [p["program_name"] for p in m["programs"][:2]], category=["nganh_dao_tao"])
    add("nganh", "DHV đào tạo bao nhiêu ngành trong năm 2026?", "DANH_SACH_NGANH", ["20"], category=["nganh_dao_tao"])
    add("nganh", "Liệt kê các ngành đào tạo của DHV năm 2026.", "DANH_SACH_NGANH",
        ["Marketing", "Tâm lý học", "Quản lý bệnh viện"], category=["nganh_dao_tao"])
    add("nganh", "Chương trình Digital Marketing thuộc ngành nào?", "HOI_CHUONG_TRINH", ["Marketing"],
        category=["nganh_dao_tao"])
    add("nganh", "Chương trình Kế toán số thuộc ngành nào?", "HOI_CHUONG_TRINH", ["Kế toán"],
        category=["nganh_dao_tao"])

    # 2. Học phí (40)
    fee = _records("08")[0]
    money = lambda key: f"{fee[key]:,}".replace(",", ".")  # noqa: E731
    for name in names:
        add("hoc_phi", f"Học phí ngành {name} năm 2026 là bao nhiêu một tín chỉ?", "HOI_HOC_PHI",
            [money("tuition_per_credit_vnd")], category=["hoc_phi"])
    for question, key in (
        ("Một tín chỉ ở DHV năm 2026 giá bao nhiêu?", "tuition_per_credit_vnd"),
        ("Đơn giá học phí theo tín chỉ của DHV là bao nhiêu?", "tuition_per_credit_vnd"),
        ("Học phí học kỳ I năm 2026 của DHV là bao nhiêu?", "tuition_amount_vnd"),
        ("Tiền học phí kỳ đầu tiên ở DHV khoảng bao nhiêu?", "tuition_amount_vnd"),
        ("Học phí 10 tín chỉ học kỳ 1 là bao nhiêu tiền?", "tuition_amount_vnd"),
        ("Phí nhập học của DHV năm 2026 là bao nhiêu?", "admission_fee_vnd"),
        ("Khi nhập học phải đóng phí nhập học bao nhiêu?", "admission_fee_vnd"),
        ("Tài khoản học liệu điện tử thu bao nhiêu tiền?", "elearning_fee_vnd"),
        ("Phí học liệu điện tử khi nhập học là bao nhiêu?", "elearning_fee_vnd"),
        ("Lệ phí kiểm tra năng lực Tiếng Anh là bao nhiêu?", "english_test_fee_vnd"),
        ("Kiểm tra trình độ tiếng Anh đầu vào tốn bao nhiêu?", "english_test_fee_vnd"),
        ("Tổng các khoản cơ bản phải đóng học kỳ I là bao nhiêu?", "total_cost_vnd"),
        ("Tổng tiền phải đóng khi nhập học học kỳ 1 là bao nhiêu?", "total_cost_vnd"),
    ):
        add("hoc_phi", question, "HOI_HOC_PHI", [money(key)], category=["hoc_phi"])
    add("hoc_phi", "Ngoài học phí thì khi nhập học phải đóng thêm những khoản nào?", "HOI_HOC_PHI",
        [money("admission_fee_vnd"), money("elearning_fee_vnd")], category=["hoc_phi"])
    add("hoc_phi", "Học kỳ I tân sinh viên đăng ký bao nhiêu tín chỉ?", "HOI_HOC_PHI",
        [f"{fee['credits']} tín chỉ"], category=["hoc_phi"])
    # Ngành DHV không đào tạo: không được gán số liệu chung cho ngành đó.
    for unknown in ("Y khoa", "Dược", "Kiến trúc", "Điều dưỡng", "Báo chí"):
        add("hoc_phi", f"Học phí ngành {unknown} của DHV là bao nhiêu?", "HOI_HOC_PHI",
            ["không tìm thấy ngành"], forbidden=[money("tuition_per_credit_vnd"), money("tuition_amount_vnd")])

    # 3. Điểm sàn (40): ngưỡng nhận hồ sơ, khác điểm trúng tuyển
    thresholds = [r for r in _records("03") if r["record_type"] == "application_threshold"]
    general = {r["method"]: r["raw_value"] for r in thresholds if not r.get("major_name")}
    special = {r["major_name"].lower(): r["raw_value"] for r in thresholds if r.get("major_name")}
    for name in names:
        add("diem_san", f"Điểm sàn ngành {name} theo điểm thi tốt nghiệp THPT năm 2026 là bao nhiêu?",
            "HOI_NGUONG_DAU_VAO", [special.get(name.lower(), general["thpt"])], category=["phuong_thuc_xet_tuyen"],
            method="thpt", record_type="application_threshold")
    for name in [n for n in names if n.lower() not in special][:10]:
        add("diem_san", f"Ngưỡng nhận hồ sơ ngành {name} theo điểm đánh giá năng lực là bao nhiêu?",
            "HOI_NGUONG_DAU_VAO", [general["dgnl"]], category=["phuong_thuc_xet_tuyen"],
            method="dgnl", record_type="application_threshold")
    supplementary = {}
    for r in _records("05"):
        if r["record_type"] == "supplementary_threshold" and r["method"] == "thpt" and r.get("major_name"):
            supplementary.setdefault(r["major_name"], r["raw_value"])
    for name, value in list(supplementary.items())[:10]:
        add("diem_san", f"Điểm sàn xét tuyển bổ sung ngành {name} theo điểm thi THPT là bao nhiêu?",
            "HOI_XET_TUYEN_BO_SUNG", [value], category=["xet_tuyen_bo_sung"],
            method="thpt", record_type="supplementary_threshold", retrieval_entities={"major_name": name})

    # 4. Điểm trúng tuyển (30)
    scores: dict[str, dict[str, str]] = {}
    for r in _records("01"):
        if len(r.get("major_code") or "") == 7:  # bỏ dòng chương trình (mã 9 số)
            scores.setdefault(r["major_name"], {})[r["method"]] = r["raw_value"].replace("(*)", "")
    labels = {"thpt": "điểm thi tốt nghiệp THPT", "hoc_ba": "học bạ", "dgnl": "điểm đánh giá năng lực"}
    for name, by_method in list(scores.items())[:10]:
        for method, label in labels.items():
            add("diem", f"Điểm trúng tuyển đợt 1 ngành {name} xét theo {label} năm 2026 là bao nhiêu?",
                "HOI_DIEM_TRUNG_TUYEN", [by_method[method]], category=["diem_trung_tuyen"],
                method=method, record_type="admission_score", retrieval_entities={"major_name": name})

    # 5. Thủ tục nhập học (30)
    for question, intent, contains in (
        ("Hồ sơ nhập học DHV cần mang những giấy tờ gì?", "HOI_HO_SO", ["Học bạ THPT", "Căn cước"]),
        ("Giấy tờ nhập học có cần công chứng không?", "HOI_HO_SO", ["không cần công chứng"]),
        ("Nhập học có cần giấy chứng nhận kết quả thi tốt nghiệp THPT không?", "HOI_HO_SO",
         ["Giấy chứng nhận kết quả thi tốt nghiệp THPT"]),
        ("Khi nhập học có cần mang thư mời nhập học không?", "HOI_HO_SO", ["Thư mời nhập học"]),
        ("Đi nhập học có cần mang căn cước công dân không?", "HOI_HO_SO", ["Căn cước"]),
        ("Hồ sơ nhập học cần bản gốc hay bản sao?", "HOI_HO_SO", ["bản gốc"]),
        ("Nhập học DHV ở đâu?", "HOI_NHAP_HOC", ["194 Lê Đức Thọ", "37 Kinh Dương Vương"]),
        ("Địa chỉ cơ sở 1 tiếp nhận nhập học là gì?", "HOI_NHAP_HOC", ["194 Lê Đức Thọ"]),
        ("Cơ sở 2 nhận hồ sơ nhập học ở địa chỉ nào?", "HOI_NHAP_HOC", ["37 Kinh Dương Vương"]),
        ("Nhập học trực tiếp thì đến cơ sở nào của trường?", "HOI_NHAP_HOC", ["194 Lê Đức Thọ"]),
        ("DHV tiếp nhận nhập học từ ngày nào đến ngày nào?", "HOI_NHAP_HOC", ["11/08/2026", "10/09/2026"]),
        ("Khi nào trường bắt đầu nhận nhập học?", "HOI_NHAP_HOC", ["11/08/2026"]),
        ("Hạn cuối làm thủ tục nhập học là ngày nào?", "HOI_NHAP_HOC", ["10/09/2026"]),
        ("Trường nhận nhập học trong khung giờ nào?", "HOI_NHAP_HOC", ["06:00", "18:00"]),
        ("Mấy giờ trường bắt đầu tiếp nhận hồ sơ nhập học?", "HOI_NHAP_HOC", ["06:00"]),
        ("Thứ Bảy, Chủ nhật có làm thủ tục nhập học được không?", "HOI_NHAP_HOC", ["Chủ nhật"]),
        ("Ngày lễ trường có tiếp nhận nhập học không?", "HOI_NHAP_HOC", ["ngày lễ"]),
        ("Có mấy hình thức nhập học ở DHV?", "HOI_NHAP_HOC", ["trực tiếp", "trực tuyến"]),
        ("Nhập học trực tuyến thực hiện trên hệ thống nào?", "HOI_NHAP_HOC", ["UniZone"]),
        ("Em có thể nhập học online không?", "HOI_NHAP_HOC", ["UniZone"]),
        ("Thí sinh trúng tuyển cần làm gì tiếp theo?", "HOI_NHAP_HOC", ["xác nhận nhập học"]),
        ("Hạn xác nhận nhập học trên cổng của Bộ Giáo dục là khi nào?", "HOI_NHAP_HOC", ["21/8/2026"]),
        ("Xác nhận nhập học trước ngày nào để hưởng ưu đãi cao nhất?", "HOI_NHAP_HOC", ["13/8/2026"]),
        ("Ngày tựu trường của tân sinh viên DHV là ngày nào?", "HOI_NHAP_HOC", ["03/9/2026"]),
        ("Khi nào tân sinh viên K2026 tựu trường?", "HOI_NHAP_HOC", ["03/9/2026"]),
        ("Tân sinh viên được tặng những gì sau khi nhập học?", "HOI_NHAP_HOC", ["Balo"]),
        ("Bộ quà tặng tân sinh viên gồm những gì?", "HOI_NHAP_HOC", ["Balo", "Hộp đựng bút"]),
        ("Tân sinh viên có được tặng Office 365 không?", "HOI_NHAP_HOC", ["Office 365"]),
        ("Office 365 tặng tân sinh viên dùng được bao lâu?", "HOI_NHAP_HOC", ["01 năm"]),
        ("Sau khi nhập học có được cấp mã số sinh viên không?", "HOI_NHAP_HOC", ["mã số sinh viên"]),
    ):
        add("nhap_hoc", question, intent, contains, category=["lich_tuyen_sinh" if intent == "HOI_LICH_TUYEN_SINH" else "ho_so"])

    # 6. Hội thoại hỗn hợp (20): câu hỏi nối tiếp dựa vào ngành ở lượt trước
    codes = {m["major_name"].lower(): m["major_code"] for m in majors}
    for name in ("Công nghệ thông tin", "Marketing", "Luật", "Quản trị kinh doanh", "Thương mại điện tử"):
        context = [{"question": f"Mã ngành {name} của DHV là gì?", "answer_contains": [codes[name.lower()]]}]
        family = "dialogue_" + codes[name.lower()]
        score = next(v for k, v in scores.items() if k.lower() == name.lower())["thpt"]
        add("hoi_thoai", "Còn học phí ngành này thì sao?", "HOI_HOC_PHI", [money("tuition_per_credit_vnd")],
            category=["hoc_phi"], conversation=context, family_id=family)
        add("hoi_thoai", "Điểm trúng tuyển ngành này theo điểm thi THPT là bao nhiêu?", "HOI_DIEM_TRUNG_TUYEN",
            [score], category=["diem_trung_tuyen"], conversation=context, family_id=family,
            method="thpt", record_type="admission_score", retrieval_entities={"major_name": name})
        add("hoi_thoai", "Thế điểm sàn ngành đó theo điểm thi THPT là bao nhiêu?", "HOI_NGUONG_DAU_VAO",
            [special.get(name.lower(), general["thpt"])], category=["phuong_thuc_xet_tuyen"], conversation=context,
            family_id=family, method="thpt", record_type="application_threshold")
        add("hoi_thoai", "Mã ngành đó là gì?", "HOI_NGANH", [codes[name.lower()]],
            category=["nganh_dao_tao"], conversation=context, family_id=family)
    return cases


def main() -> None:
    cases = build()
    counts = {topic: sum(c["topic"] == topic for c in cases) for topic in QUOTA}
    assert counts == QUOTA, counts
    assert len({c["id"] for c in cases}) == len(cases) == 200
    OUT.mkdir(parents=True, exist_ok=True)
    # Keep all four questions of one dialogue family in the same split.
    dialogue_families = list(dict.fromkeys(c["family_id"] for c in cases if c["topic"] == "hoi_thoai"))
    held_out_family = dialogue_families[-1]
    splits = {"dev": [], "holdout": []}
    for case in cases:
        held_out = case["family_id"] == held_out_family if case["topic"] == "hoi_thoai" else int(case["id"][-3:]) % 5 == 0
        splits["holdout" if held_out else "dev"].append(case)
    for name, rows in splits.items():
        (OUT / f"{name}.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8", newline="\n"
        )
    print(counts, {name: len(rows) for name, rows in splits.items()}, file=sys.stderr)


if __name__ == "__main__":
    main()
