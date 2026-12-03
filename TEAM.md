# Team

LAB 19 · Dataset từ môi trường dự toán ngoại trú. [Rubric](RUBRIC.md)

## Thông tin nhóm

- Tên nhóm: `NguyenHoangAn`
- Lớp: `L3B`
- Nơi nộp: [Repo bài làm cá nhân](https://github.com/hoangan06/K5-L3B-Track3-DAY19-NguyenHoangAn-2A202604025-SyntheticDatasetLab)
- Task: dự toán ngoại trú từ bảng giá bệnh viện trong tình huống giả lập.

## Thành viên

| STT | Họ và tên | MSSV | Vai |
| --: | --------- | ---- | --- |
| 1 | Nguyễn Hoàng Ân | 2A202604025 | Environment, verifier, dataset và báo cáo |

## NguyenHoangAn-2A202604025

### Phần việc phụ trách

Phụ trách cả hai phần của bài cá nhân: dựng môi trường, viết verifier, sinh và lọc dataset, lập báo cáo.

### Đóng góp cụ thể

- Chọn 12 dòng giá của hai cơ sở và sinh task theo seed. Verifier đối chiếu mã dịch vụ, số lượng, số tiền và mã lý do. Ca chọn nhầm dịch vụ cùng giá qua bộ chấm chỉ nhìn tiền và bị verifier đầy đủ loại vì sai mã.
- Chạy 48 task bằng Qwen3 4B Instruct local trên WSL. Giữ 25 mẫu, loại 23 phản hồi gồm 11 ca sai tiền, 7 ca sai trạng thái và 5 ca sai JSON. Log giữ riêng hai pilot Qwen2.5 1.5B, hai lượt OpenRouter bị HTTP 429 và lượt Gemma 4 trả phí để đối chiếu.
- Có dùng Codex hỗ trợ triển khai, kiểm thử và viết báo cáo.

### Bằng chứng

Chạy `python3 -B -m lab19 report --run-id qwen3-local-v1` để chấm lại và đếm mẫu của lần chạy chính. [Môi trường](lab19/environment.py) · [Verifier](lab19/verifier.py) · [Log gốc](data/rollouts.jsonl) · [Ca thử](data/redteam.jsonl) · [Báo cáo](README.md)
