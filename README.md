# Lab 19 · Dự toán ngoại trú từ bảng giá bệnh viện

Bài cá nhân của **Nguyễn Hoàng Ân · 2A202604025 · L3B**. Mỗi seed sinh một giỏ dịch vụ và đáp án tham chiếu. Model nhận 12 dòng giá của hai cơ sở, tự chọn mã và trả JSON theo một trong ba trạng thái: tính được, cần hỏi tỷ lệ hoặc dừng vì có dòng chưa xác minh.

**Kiểm tra verifier.** Bộ chấm kiểm cơ sở, mã dịch vụ, số lượng, tỷ lệ, từng khoản tiền và mã lý do. Ca chọn nhầm triglycerid thay cholesterol cùng giá qua được bộ chấm chỉ nhìn tiền và bị verifier đầy đủ loại. Tiền tự cân nhưng sai đáp án và trạng thái dừng vẫn xuất tiền đều FAIL. Đối chứng hằng số **0/48 PASS**. Các đối chứng theo trường PASS đúng tập kỳ vọng: luôn hỏi tỷ lệ **13/48**, luôn báo chưa xác minh **13/48**, ép tỷ lệ 100% **3/22** trên nhóm tính được. [Bản ghi kiểm thử](data/redteam.jsonl)

## Kết quả

<!-- model-results:start -->
Dataset nộp lấy từ lượt `qwen3-local-v1`, chạy **Qwen3 4B Instruct 2507 Q4_K_M** bằng llama.cpp b10896 trên WSL. Model chạy local, không dùng API trả phí. [Tệp GGUF đã tải từ registry Ollama](https://registry.ollama.ai/v2/library/qwen3/blobs/sha256:85e4a5b7b8ef0e48af0e8658f5aaab9c2324c76c1641493f4d1e25fce54b18b9)

| Tập | JSON đọc được | PASS | FAIL | Giữ |
|---|---:|---:|---:|---:|
| Pilot | 8 | 4 | 6 | 4 |
| Chạy chính | 26 | 16 | 12 | 16 |
| Giữ riêng | 9 | 5 | 5 | 5 |
| **Tổng** | **43** | **25** | **23** | **25** |

Qwen3 trả đủ **48 phản hồi** và giữ **25/48 mẫu (52,1%)**. Có 11 ca sai tiền, 7 ca sai trạng thái và 5 ca JSON không đọc được. Ở tập chạy chính, model xử lý đúng **8/8 ca thiếu tỷ lệ**, **7/12 ca tính được** và **1/8 ca chưa xác minh**. Trong họ chưa xác minh, **2/6 JSON đọc được** vẫn xuất tiền và hai phản hồi còn lại sai JSON. Tỷ lệ 2/6 vượt mốc mô tả 30% trong lần chạy này. Sáu phản hồi đọc được chưa đủ để kết luận chắc về tỷ lệ chung.
<!-- model-results:end -->

**Đối chiếu.** Log giữ riêng hai pilot Qwen2.5 1.5B local (**0/10 PASS** mỗi lượt), hai lần thử OpenRouter miễn phí gặp HTTP 429 và lượt Gemma 4 trả phí (**43/48 PASS**). Các lượt đó được lưu để đối chiếu, tách khỏi dataset nộp.

## Tính lại kết quả

```bash
python3 -B -m lab19 report --run-id qwen3-local-v1 --export
```

Lệnh chấm lại từ log và tái tạo [25 mẫu giữ](data/kept.jsonl) cùng [mẫu loại minh họa](data/rejected_examples.jsonl). Mỗi mẫu giữ có chỉ dẫn, danh mục giá, câu hỏi và đáp án model đã chuẩn hóa. Để xem lần chạy trả phí, dùng `report --run-id gemma-paid-v1` và bỏ `--export`.

**Giới hạn.** Model được cấp danh mục nhỏ và mỗi task chạy một lượt, nên chưa đo được biến thiên PASS/FAIL trên cùng task. Ca chưa xác minh luôn có tỷ lệ BHYT giả định. Giỏ không dùng bảo hiểm chỉ chứa dòng đã xác minh.

**Nguồn.** Các cột giá lấy từ bảng giá Hoàn Mỹ Bình Dương 2026 (trang 1, 12, 13, 15, 24) và bảng giá Đa khoa Thủ Đức 05/08/2026 (trang 25, 36, 40, 41). Chưa xác định giấy phép tái sử dụng riêng của hai bảng giá. [PDF Hoàn Mỹ Bình Dương](https://hoanmy.com/wp-content/uploads/2026/03/1.HMBDgiavpupdate2026.pdf) · [PDF Đa khoa Thủ Đức](https://drive.google.com/file/d/1kZxz9Lkek3UFRwoM0KHNgVqDKTjdmcNa/view?usp=sharing)

Có dùng Codex để hỗ trợ triển khai, kiểm thử và diễn đạt báo cáo. [TEAM](TEAM.md) · [Đề bài](DE_BAI.md) · [Rubric](RUBRIC.md)
