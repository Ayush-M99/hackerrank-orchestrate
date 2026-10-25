# Screenshot cross-check: local OCR vs hosted vision model

Vision model: `nvidia/nemotron-3.5-super-vl-120b-a12b` (NVIDIA build). OCR: RapidOCR + layout interpreter (`audit/evidence/media.py`). The pipeline uses the OCR reading; this table shows where an independent model agrees.

| evidence | file | OCR resources | VLM resources | resource agreement | OCR emails | VLM emails | email agreement |
|---|---|---|---|---|---|---|---|
| evidence_04 | account_admin_console_20260926.png | 1 | 1 | 0 | 1 | 1 | 1 |
| evidence_09 | search_index_inspector_20260901.png | 2 | 2 | 2 | 2 | 2 | 1 |
| evidence_14 | connector_management_console_20260807.png | 2 | 2 | 2 | 2 | 2 | 2 |
| evidence_19 | analytics_profile_view_20260713.png | 1 | 1 | 0 | 1 | 1 | 1 |
| evidence_23 | customer_export_console_20260618.png | 4 | 4 | 4 | 4 | 4 | 4 |
| evidence_28 | support_ticket_console_20260524.png | 1 | 1 | 1 | 1 | 1 | 1 |
| evidence_32 | backup_restore_console_20260429.png | 4 | 4 | 4 | 4 | 4 | 4 |
| evidence_37 | security_audit_explorer_20260905.png | 6 | 6 | 6 | 0 | 0 | 0 |
| evidence_42 | deleted_account_reference_20260310.png | 1 | 1 | 0 | 1 | 0 | 0 |
| evidence_46 | object_storage_browser_20260213.png | 1 | 0 | 0 | 0 | 0 | 0 |
| evidence_60 | marketing_profile_console.png | 1 | 1 | 1 | 1 | 1 | 1 |

**Resource ids:** 20 agreed; OCR recall vs VLM 87.0%, VLM recall vs OCR 83.3%.
**Emails:** 15 agreed; OCR recall vs VLM 93.8%, VLM recall vs OCR 88.2%.

Disagreements:
- `evidence_04`: OCR only ['account_5762'], VLM only ['user_11']
- `evidence_09`: OCR only ['g.silva76.jr@gmail.com'], VLM only ['g.silva76jr@gmail.com']
- `evidence_19`: OCR only ['analytics_7438'], VLM only ['user_20']
- `evidence_42`: OCR only ['leonie.g9352@outlook.com', 'tombstone_17'], VLM only ['user_17']
- `evidence_46`: OCR only ['object_19'], VLM only []

Model calls: {'nvidia/nemotron-3.5-super-vl-120b-a12b': {'calls': 11, 'cache_hits': 0, 'errors': 0, 'input_tokens': 23632, 'output_tokens': 1663, 'seconds': 89.7}}
