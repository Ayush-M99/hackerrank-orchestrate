# Usage Report — final full-dataset run

Run that produced the submitted `output.csv`:

```bash
python3 code/main.py --fresh-ocr      # cleared the OCR cache first, so every screenshot was re-read
```

Raw counters are written by `code/main.py` to `code/cache/usage.json`.

## Models

| Provider | Model | Role | Where it runs |
|---|---|---|---|
| RapidOCR (open source, PaddleOCR-derived) | `rapidocr-onnxruntime` 1.2.3 — DBNet text detection + CRNN text recognition (ONNX) | Reads the 11 console screenshots | Local CPU via onnxruntime 1.29.0 |
| — | No LLM / hosted model | Intent, identity, state, policy and planning are deterministic code | — |

The design choice was deliberate: every output field is an exact identifier or a fixed ordering
rule, so hosted LLM calls were not needed for accuracy. The engine exposes a single seam
(`audit/evidence/media.py::ocr_boxes` and `audit/intent.py::classify`) where a hosted
vision/LLM model could be added later.

## Per-model calls, tokens and cost

| Model | Calls | Input tokens | Output tokens | Total tokens | Est. cost |
|---|---|---|---|---|---|
| pypdf / Poppler pdftotext (local) | 4 PDFs, text cached by hash | n/a | n/a | n/a | $0.00 |
| RapidOCR (local) | 11 image inferences (935 text boxes) | n/a (images) | n/a | n/a | $0.00 (local CPU, ~22.8 s total, ~2.1 s/image) |
| Hosted LLM | 0 | 0 | 0 | 0 | $0.00 |
| **Overall** | **11 local inferences, 0 API calls** | **0** | **0** | **0** | **$0.00** |

## Per-request figures (518 requests)

| Figure | Value |
|---|---|
| Hosted model calls per request | 0 |
| Tokens per request (total / average) | 0 / 0 |
| OCR inferences per request | 11 / 518 ≈ 0.021 (each screenshot is read once, shared by all requests) |
| Estimated cost per request | $0.00 |
| Wall-clock, full run with fresh OCR | 23.8 s (≈ 46 ms per request; ~23 s of it is OCR) on 4 vCPU x86_64 — OCR time varies with CPU load (20–36 s observed) |
| Wall-clock, full run with OCR cache | ≈ 1.2 s (identifier-indexed linking; ~0.6 ms per request at 10x scale) |

## Efficiency notes

- Evidence (94 files → ~2,950 observations) is parsed **once** per run and indexed by resource;
  an inverted identifier index means each request only touches observations sharing one of its
  identifiers, so cost grows with the evidence about that person, not with the dataset size.
- OCR output is cached by image SHA-256 (`code/cache/ocr/`), making reruns bit-identical and
  removing the OCR dependency for anyone re-running the submission.
- No API keys, credentials or network access are required.
