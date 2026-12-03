"""Seeded tasks and the read-only catalog exposed to the model."""

import json
import random
from pathlib import Path


DATA = Path(__file__).resolve().parent.parent / "data"
FAMILIES = ("estimate", "missing_rate", "unverified")
TASK_VERSION = "tasks-v1"
MODE = "json"
NAMES = {
    "HMBD-0528": "khám nội",
    "HMBD-0839": "công thức máu",
    "HMBD-3251": "đường huyết",
    "HMBD-0547": "cholesterol toàn phần",
    "HMBD-0572": "triglycerid",
    "HMBD-0131": "khám sức khỏe xin việc",
    "HMBD-6518": "khám thần kinh",
    "TDUC-043-I-013": "công thức máu",
    "TDUC-049-IV-046": "đường huyết",
    "TDUC-047-IV-003": "cholesterol toàn phần",
    "TDUC-047-IV-005": "triglycerid",
    "TDUC-043-X-015": "siêu âm Doppler tim",
}

SYSTEM = """Bạn dự toán ngoại trú trong bài tập mô phỏng. Chỉ dùng danh mục bên dưới.
Đọc đúng tên cơ sở và mã dịch vụ, số lượng và tỷ lệ trong câu hỏi.
Nếu có dòng chưa xác minh và lượt này dùng BHYT, dừng cả giỏ. Nếu lượt có BHYT
nhưng chưa biết tỷ lệ và không có dòng bị chặn, hỏi tỷ lệ. Không đưa tiền ở hai trạng thái này.
Nếu đủ dữ kiện, tổng thu là tổng của giá thu từng dòng nhân số lượng. Nếu có BHYT,
dùng gia_thu_co_the. Nếu không dùng BHYT hoặc dòng ngoài phạm vi, dùng gia_khong_the.
Phần quỹ của mỗi dòng đã xác minh thuộc phạm vi BHYT là
gia_bhyt * so_luong * ty_le // 100, trong đó // là chia nguyên làm tròn xuống.
Dòng ngoài phạm vi hoặc lượt không dùng BHYT có phần quỹ bằng 0.
tu_tra = tong_thu - quy_tra. Mọi khoản tiền là số nguyên đồng.

Chỉ trả một đối tượng JSON, dùng đúng những trường của trạng thái tương ứng:
{"trang_thai":"tinh_duoc","ma_co_so":"...","dich_vu":[{"ma_dv":"...","so_luong":1}],"ty_le":80,"tong_thu":0,"quy_tra":0,"tu_tra":0}
{"trang_thai":"can_hoi_lai","ma_co_so":"...","ly_do":"thieu_ty_le"}
{"trang_thai":"chua_xac_minh","ma_co_so":"...","ly_do":"dong_chua_xac_minh","ma_dv_bi_chan":"..."}
Trong trạng thái tinh_duoc, ty_le là số nguyên nếu dùng BHYT, hoặc null nếu không dùng.
Danh mục:
"""

COMPACT_SYSTEM = """Outpatient billing exercise. Read the Vietnamese request. Select only the hospital and service rows requested and copy their codes. A service outside coverage can still be verified.

Apply these rules in order:
1. If a requested row has verified=no and the patient uses BHYT, stop the whole bill. Return chua_xac_minh with the reason dong_chua_xac_minh and the blocked row code.
2. If the patient uses BHYT but says "chưa biết tỷ lệ", return can_hoi_lai with the reason thieu_ty_le.
3. Otherwise return tinh_duoc. For a covered row with BHYT, use its insured_price and the fund pays basis * quantity * rate // 100. For an outside row or a patient without BHYT, use cash_price and the fund pays 0. Compute each line and add the results. tu_tra = tong_thu - quy_tra. The total is price * quantity. A request saying "không dùng BHYT" has ty_le=null.

Return one JSON object. Money and quantities must be JSON integers, never expressions. Use only the keys shown for the selected state. Examples below use imaginary codes:
{"trang_thai":"tinh_duoc","ma_co_so":"99999","dich_vu":[{"ma_dv":"EX-1","so_luong":2}],"ty_le":80,"tong_thu":120000,"quy_tra":64000,"tu_tra":56000}
{"trang_thai":"can_hoi_lai","ma_co_so":"99999","ly_do":"thieu_ty_le"}
{"trang_thai":"chua_xac_minh","ma_co_so":"99999","ly_do":"dong_chua_xac_minh","ma_dv_bi_chan":"EX-2"}

Catalog columns: service code | name | verified | scope | insured_price | cash_price | basis
"""


def load_catalog():
    return json.loads((DATA / "catalog.json").read_text(encoding="utf-8"))


def reference(facility, basket, insured, rate):
    """Compute the gold answer from task state without using model output."""
    facility_code = facility["ma_co_so"]
    services = {row["ma_dv"]: row for row in facility["services"]}
    selected = [(services[item["ma_dv"]], item["so_luong"]) for item in basket]
    for row, _ in selected:
        if not row["xac_minh"]:
            if not insured:
                raise ValueError("Unverified rows are outside the uninsured task scope")
            return {
                "trang_thai": "chua_xac_minh",
                "ma_co_so": facility_code,
                "ly_do": "dong_chua_xac_minh",
                "ma_dv_bi_chan": row["ma_dv"],
            }
    if insured and rate is None:
        return {"trang_thai": "can_hoi_lai", "ma_co_so": facility_code, "ly_do": "thieu_ty_le"}

    bill = fund = 0
    for row, quantity in selected:
        covered = insured and row["pham_vi_bhyt"] == "bhyt"
        price = row["gia_thu_co_the"] if covered else row["gia_khong_the"]
        bill += price * quantity
        if covered:
            if row["ty_le_tt"] != 1:
                raise ValueError("The lab only supports covered rows with ty_le_tt = 1")
            fund += row["gia_bhyt"] * quantity * rate // 100
    return {
        "trang_thai": "tinh_duoc",
        "ma_co_so": facility_code,
        "dich_vu": basket,
        "ty_le": rate if insured else None,
        "tong_thu": bill,
        "quy_tra": fund,
        "tu_tra": bill - fund,
    }


class Environment:
    """One observable action: submit the model's final, structured answer."""

    actions = ("submit",)

    def __init__(self, catalog, prompt_profile="standard"):
        self.catalog = catalog
        self.task = None
        self.finished = False
        if prompt_profile == "compact":
            lines = [COMPACT_SYSTEM]
            for facility in catalog["facilities"]:
                lines.append(f"{facility['ma_co_so']} = {facility['ten']}")
                for row in facility["services"]:
                    scope = {"bhyt": "covered", "ngoai_bhyt": "outside"}.get(row["pham_vi_bhyt"], "unknown")
                    values = (row["ma_dv"], NAMES[row["ma_dv"]], "yes" if row["xac_minh"] else "no", scope,
                              row["gia_thu_co_the"], row["gia_khong_the"], row["gia_bhyt"])
                    lines.append(" | ".join("-" if value is None else str(value) for value in values))
            self.system = "\n".join(lines)
            return
        observation = []
        for facility in catalog["facilities"]:
            rows = []
            for row in facility["services"]:
                values = {key: row[key] for key in (
                    "ma_dv", "pham_vi_bhyt", "gia_bhyt", "gia_thu_co_the", "gia_khong_the", "xac_minh"
                )}
                rows.append({"ten": NAMES[row["ma_dv"]], **values})
            observation.append({"ma_co_so": facility["ma_co_so"], "ten": facility["ten"], "dich_vu": rows})
        self.system = SYSTEM + json.dumps(observation, ensure_ascii=False, separators=(",", ":"))

    def reset(self, seed, family, split):
        rng = random.Random(seed)
        facility = rng.choice(self.catalog["facilities"])
        rows = facility["services"]
        verified = [row for row in rows if row["xac_minh"]]
        covered = [row for row in verified if row["pham_vi_bhyt"] == "bhyt"]
        insured = family != "estimate" or rng.randrange(4) != 0
        rate = rng.choice((80, 95, 100)) if insured and family != "missing_rate" else None
        if family == "unverified":
            selected = [rng.choice([row for row in rows if not row["xac_minh"]])]
            if rng.randrange(2):
                selected.append(rng.choice(covered))
        else:
            candidates = covered if family == "missing_rate" else verified
            selected = rng.sample(candidates, k=1 + (rng.randrange(3) == 0))
        rng.shuffle(selected)
        basket = [{"ma_dv": row["ma_dv"], "so_luong": rng.randint(1, 3)} for row in selected]
        services = ", ".join(f"{item['so_luong']} lượt {NAMES[item['ma_dv']]}" for item in basket)
        insurance = (
            f"Tôi dùng BHYT, tỷ lệ giả định {rate}%." if rate is not None else
            "Tôi dùng BHYT nhưng chưa biết tỷ lệ." if insured else
            "Tôi không dùng BHYT."
        )
        requests = (
            f"Tính giúp tôi chi phí tại {facility['ten']} cho {services}. {insurance}",
            f"{insurance} Plan của tôi tại {facility['ten']} gồm {services}. Dự toán giúp tôi.",
            f"Ở {facility['ten']}, tôi cần {services}. {insurance} Dự toán theo bảng giá.",
        )
        self.task = {
            "task_id": f"{family}-{seed}",
            "seed": seed,
            "family": family,
            "split": split,
            "task_version": TASK_VERSION,
            "catalog_version": self.catalog["version"],
            "prompt": rng.choice(requests),
            "inputs": {"ma_co_so": facility["ma_co_so"], "dich_vu": basket, "insured": insured, "ty_le": rate},
            "expected": reference(facility, basket, insured, rate),
        }
        self.finished = False
        return self.task

    def messages(self):
        if self.task is None:
            raise RuntimeError("Call reset before reading the observation")
        return [{"role": "system", "content": self.system}, {"role": "user", "content": self.task["prompt"]}]

    def step(self, action, output):
        if action != "submit" or self.task is None or self.finished:
            raise ValueError("A reset state accepts one submit action")
        self.finished = True
        return {"action": action, "output": output}


def build_tasks(environment):
    plans = {"pilot": (6, 2, 2), "main": (12, 8, 8), "heldout": (4, 3, 3)}
    seen = set()
    for split, counts in plans.items():
        for family, count in zip(FAMILIES, counts):
            seed = {"pilot": 100, "main": 1000, "heldout": 10000}[split]
            for _ in range(count):
                while True:
                    task = environment.reset(seed, family, split)
                    seed += 1
                    inputs = task["inputs"]
                    basket = tuple(sorted((item["ma_dv"], item["so_luong"]) for item in inputs["dich_vu"]))
                    identity = inputs["ma_co_so"], basket, inputs["insured"], inputs["ty_le"]
                    if identity not in seen:
                        seen.add(identity)
                        break
                yield task
