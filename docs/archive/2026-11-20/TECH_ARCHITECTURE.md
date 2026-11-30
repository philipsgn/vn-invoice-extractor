# Technical Architecture — Trợ lý Kế toán OCR

> Trạng thái: Proposed architecture, chưa triển khai.
> Quy mô thiết kế: dưới 10.000 documents/ngày, private/hybrid, Web + XLSX + API.

## 1. Quyết định kiến trúc

Chọn **modular monolith cho business/API + async OCR workers**:

- Một backend FastAPI chứa các module domain có ranh giới rõ.
- Worker tách process để OCR/AI không chặn API và scale theo CPU/GPU.
- PostgreSQL là system of record cho metadata/versions.
- S3-compatible object storage cho file gốc và artifacts.
- Redis + Celery cho queue/retry; Redis không phải nơi lưu kết quả hóa đơn duy nhất.
- Next.js cho Web review.
- Docker trên Linux private; không đưa Kubernetes/microservices vào baseline.

Cách này giảm distributed-systems overhead cho SME nhưng vẫn tách được workload nặng. Chỉ tách thêm service khi có nhu cầu scale, ownership hoặc isolation được đo chứng minh.

## 2. System context

```mermaid
flowchart LR
    U["Kế toán / Reviewer"] --> W["Web review"]
    A["Quản trị / Auditor"] --> W
    C["Phần mềm kế toán / Integration client"] --> API["REST API"]
    W --> API
    API --> SYS["Invoice OCR System"]
    SYS --> IDP["Enterprise OIDC Provider"]
    SYS --> ERP["XLSX / Approved API data"]
    SYS -. "Chỉ khi được duyệt" .-> EXT["Private hoặc external AI provider"]
```

Hệ thống bàn giao dữ liệu approved; không phải sổ cái và không tự hạch toán tại ERP.

## 3. Container architecture

```mermaid
flowchart TB
    subgraph CLIENT["Client zone"]
        WEB["Next.js Web"]
        INT["Integration client"]
    end

    subgraph APP["Private application zone"]
        RP["Reverse proxy / TLS"]
        API["FastAPI modular monolith"]
        WORKER["Celery OCR workers"]
        EXPORT["Export worker"]
    end

    subgraph DATA["Private data zone"]
        PG[("PostgreSQL")]
        REDIS[("Redis queue")]
        S3[("S3 / MinIO private objects")]
    end

    subgraph EXT["Controlled egress"]
        AI["Approved AI provider"]
    end

    WEB --> RP
    INT --> RP
    RP --> API
    API --> PG
    API --> REDIS
    API --> S3
    REDIS --> WORKER
    REDIS --> EXPORT
    WORKER --> PG
    WORKER --> S3
    EXPORT --> PG
    EXPORT --> S3
    WORKER -. "Allowlist per tenant" .-> AI
```

Production có thể dùng S3 thay MinIO; contract object storage giữ nguyên. Development có thể chạy Docker Compose, nhưng production backup/security/availability phải theo OPERATIONS.

## 4. Backend module boundaries

| Module | Trách nhiệm | Không làm |
|---|---|---|
| `identity_access` | OIDC identity, tenant, RBAC, SoD policy | Không suy quyền từ filename/request tenant |
| `ingestion` | Upload, MIME/hash/limits, source objects, idempotency | Không OCR trong request thread |
| `documents` | Document state machine, attempts, queries | Không chứa provider-specific response |
| `processing` | Pipeline orchestration, preprocessing, OCR/layout/table adapters | Không tự approve |
| `extraction` | Canonical mapping, provenance, model/schema versions | Không bịa missing values |
| `validation` | Normalization, rules, issues, validation profiles | Không kết luận pháp lý |
| `review` | Correction versions, optimistic concurrency, approve/reject/reopen | Không ghi đè raw extraction |
| `duplicates` | Exact/business duplicate candidates và decisions | Không tự delete/merge |
| `export_integration` | XLSX, approved result API, export history | Không auto-post sổ kế toán |
| `audit` | Append-only domain events và actor/correlation | Không log raw invoice content |
| `operations` | Health, config metadata, metrics hooks | Không bypass business authorization |

Ban đầu các module cùng repository/deploy unit nhưng chỉ giao tiếp qua application interfaces và shared domain contracts. Không import tùy ý vào internals của nhau.

## 5. AI/OCR pipeline

```mermaid
flowchart LR
    A["Validate input"] --> B["Page rendering / quality checks"]
    B --> C{"PDF text layer đủ tốt?"}
    C -->|Có| D["PDF text extraction"]
    C -->|Không| E["Preprocess + OCR"]
    D --> F["Document classification"]
    E --> F
    F --> G["Layout / table extraction"]
    G --> H["Canonical field mapping"]
    H --> I["Normalization + validation"]
    I --> J["Duplicate candidates"]
    J --> K["Versioned result + NEEDS_REVIEW"]
```

### 5.1 Baseline candidates cần benchmark

- **Preprocessing:** OpenCV cho orientation, deskew, denoise, crop/render normalization.
- **OCR:** PaddleOCR với cấu hình phù hợp tiếng Việt là candidate baseline.
- **Layout/table:** benchmark thành phần phù hợp từ OCR/layout stack và rules; không mặc định một model giải quyết tốt mọi bảng.
- **Structured extraction:** deterministic mapping + schema validation trước; VLM/LLM chỉ là adapter candidate nếu tăng quality đủ bù cost/risk.
- **Fallback:** local/private provider khi external provider timeout nếu tenant cho phép; không fallback âm thầm ra public cloud.

Model chính thức được chọn sau Phase 1 trên golden set. Tên candidate không phải quyết định đã benchmark.

### 5.2 Provider adapter contract

Mỗi adapter phải hỗ trợ:

- `provider_id`, model/version và capability declaration.
- Input reference an toàn, page limits và timeout/cancellation.
- Normalized provider response, raw artifact reference và error classification.
- Confidence/provenance ở mức provider thực sự hỗ trợ.
- Không tool execution hoặc network callback từ model output.
- Egress policy, tenant consent và data-retention metadata.

Provider output là untrusted input: validate JSON/schema, giới hạn kích thước, không chạy instructions trong OCR text/prompt.

### 5.3 No-hallucination boundary

- Extractor chỉ điền field có evidence hoặc derivation được khai báo.
- Missing → `null` + issue; không đoán từ context.
- Nếu VLM không trả provenance, đánh dấu document-level provenance và tăng review policy.
- Validation có thể phát hiện chênh lệch nhưng không tự thay số liệu bằng giá trị tính lại.

## 6. Data architecture

### 6.1 PostgreSQL entities

| Entity | Nội dung chính |
|---|---|
| `tenants`, `users`, `memberships`, `policies` | Identity mapping, roles, SoD/provider policy versions |
| `documents` | Tenant, status, type/direction projection, current attempt/result, timestamps |
| `source_files` | File ID, private object key, SHA-256, MIME, pages, size |
| `processing_attempts` | Stage/status, pipeline/model versions, timing, error/retry metadata |
| `extractions` | Canonical JSONB, raw artifact reference, schema version |
| `result_versions` | Corrected/approved immutable result, base extraction, actor/timestamps |
| `validation_issues` | Code/severity/blocking/path/rule/profile/override |
| `duplicate_candidates` | Matched fields, score, candidate IDs, user decision |
| `review_events`, `audit_events` | Append-only before/after/reason/actor/correlation |
| `export_jobs`, `export_items` | Approved versions, template version, artifact, status/errors |
| `idempotency_records` | Scoped key, request hash, response/reference, expiry |

Các cột search là projections của canonical/approved data, cập nhật trong cùng transaction với version tương ứng.

### 6.2 Object storage buckets/prefixes logical

- `originals`: immutable source files.
- `raw-ocr`: provider/OCR raw outputs.
- `derived-pages`: rendered/preprocessed pages nếu cần review/debug.
- `results`: versioned canonical/corrected artifacts nếu không chỉ trong DB.
- `exports`: XLSX artifacts có expiry theo policy.

Object key không dùng tên file gốc. Bucket private, encryption và retention theo SECURITY. Raw logs không được đặt chung với artifacts.

### 6.3 Transaction và consistency

- API commit document + outbox/job metadata trong một transaction trước khi trả accepted.
- Dùng transactional outbox hoặc cơ chế dispatch tương đương để tránh DB có document nhưng mất job.
- Worker commit result, issues, next state và outbox event một lần theo idempotency key.
- Message delivery là at-least-once; consumer phải idempotent.
- Signed URL/export chỉ phát sau authorization check tại thờigian yêu cầu.

## 7. API và frontend

### 7.1 FastAPI

- REST `/api/v1`, Pydantic request/response và canonical schema validation.
- Multipart upload streaming; không đọc toàn bộ batch vào memory.
- OIDC bearer token, scope/role/tenant enforcement.
- Idempotency và optimistic `base_result_version`.
- OpenAPI cho transport DTO; DATA_SCHEMA là domain source of truth.
- Correlation ID xuyên API, queue, worker, export.

### 7.2 Next.js review UI

- Server-authenticated session trao đổi với OIDC; không lưu long-lived token trong localStorage.
- Document list/filter và operational backlog.
- Split view page viewer + field form/line grid.
- Bbox overlay, next-issue navigation và keyboard workflow.
- Optimistic UI không được bỏ qua server version/RBAC.
- Signed file URLs TTL ngắn; không public caching nội dung.
- Accessibility cho luồng chính và đa ngôn ngữ nếu mở rộng sau; MVP tiếng Việt.

## 8. Security architecture

- TLS tại reverse proxy và private service/object endpoints theo deployment.
- OIDC/OAuth2; short-lived credentials và centralized secrets.
- Tenant scoped repositories/queries/object keys/export paths; PostgreSQL RLS cho business tables khi khả thi như defense-in-depth.
- RBAC + optional SoD tại application policy, không chỉ ẩn nút UI.
- Malware/content validation ở ingestion và resource limits ở decoder/renderer.
- External egress deny mặc định; chỉ worker/provider allowlist cần thiết.
- Audit append-only ở application; database/object permissions hạn chế mutation.
- Chi tiết tại [SECURITY](docs/SECURITY.md).

## 9. Reliability và scaling

### 9.1 Queue design

Tách queues logical cho OCR CPU/GPU và export để export không bị OCR chiếm hết tài nguyên. Retry backoff/jitter, timeout, max attempts, DLQ và watchdog cho stale processing jobs.

Không retry các lỗi permanent như unsupported format hoặc schema invalid. Retry provider chỉ khi chính sách dữ liệu vẫn cho phép.

### 9.2 Scale

- Scale API theo request/upload load.
- Scale workers theo pages và thờigian xử lý thực tế, không chỉ documents.
- Concurrency giới hạn theo CPU/GPU/memory và model runtime.
- Worker stateless; state nằm ở PostgreSQL/object storage.
- Nếu GPU dùng chung, scheduler phải tránh overcommit và ghi hardware profile cho evaluation.

### 9.3 Backup/rollback

- PostgreSQL backup + point-in-time recovery nếu hạ tầng hỗ trợ.
- Versioned/replicated object storage theo approved RPO.
- Model artifacts và pipeline configs immutable theo version.
- Rollback trỏ new attempts về pipeline trước; không rewrite old results.
- Restore/rollback phải được kiểm thử, không chỉ có tài liệu.

## 10. Observability

- OpenTelemetry instrumentation cho API → queue dispatch → worker → provider/export.
- Structured logs với document/attempt/correlation IDs nhưng không invoice content.
- Metrics queue depth/oldest age, attempt latency/failure/retry, validation/correction rates, export failures và cost.
- Model quality metrics từ evaluation pipeline; operational accuracy không suy ra từ confidence.
- Alert và SLO tại [OPERATIONS](docs/OPERATIONS.md).

## 11. Deployment topology

Baseline:

- Một private Linux application environment chạy reverse proxy, Web/API và workers bằng containers.
- PostgreSQL và object storage có backup/permissions riêng; Redis không chứa dữ liệu bắt buộc duy nhất.
- Có thể tách GPU worker sang node riêng mà không đổi domain API.
- OIDC và observability là private/approved dependencies.
- Production không dùng local container filesystem làm durable storage.

Không mặc định active-active/multi-region. Availability và DR phải cân bằng chi phí SME theo SLO được duyệt.

## 12. Architecture decisions và trade-offs

| ID | Quyết định | Lý do | Trade-off/revisit trigger |
|---|---|---|---|
| `ADR-001` | Modular monolith + workers | Đơn giản vận hành, scale OCR độc lập | Tách khi ownership/scale/isolation có bằng chứng |
| `ADR-002` | Model chọn sau benchmark | Tránh chốt OCR/VLM theo giả định | Phase 1 phải ghi model decision và metrics |
| `ADR-003` | Human review bắt buộc MVP | Confidence và critical errors chưa được kiểm chứng | Chỉ đổi bằng risk-based PRD/evaluation mới |
| `ADR-004` | PostgreSQL JSONB + projections | Canonical linh hoạt, search vẫn hiệu quả | Tách search service nếu query/scale vượt nhu cầu |
| `ADR-005` | S3-compatible private objects | Tránh binary trong DB, dễ private/hybrid | Lifecycle/DR phải được cấu hình rõ |
| `ADR-006` | REST async + polling MVP | Dễ tích hợp và kiểm thử | Webhook chỉ thêm khi có consumer/security requirement |
| `ADR-007` | External AI deny mặc định | Dữ liệu kế toán nhạy cảm | Bật theo tenant/provider assessment |
| `ADR-008` | Không Kubernetes baseline | Quy mô không cần thêm control plane | Revisit khi multi-node/team/SLA yêu cầu |

## 13. Non-goals kiến trúc

- Không xây event-sourcing/microservices đầy đủ cho MVP.
- Không dùng vector database/LLM nếu không có use case và benchmark cần thiết.
- Không tự động train online từ correction.
- Không tích hợp trực tiếp từng ERP trong core; dùng adapter/export versioned.
- Không coi OCR output là nguồn pháp lý thay file gốc.

## 14. Technical gates

Trước pilot phải có:

1. Reproducible baseline và evaluation report.
2. End-to-end state/result/correction/export version tests.
3. Tenant/RBAC/SoD negative tests và upload security tests.
4. Retry/DLQ/idempotency/backup-restore/model-rollback tests.
5. Reference và peak load reports.
6. External AI policy và audit/log-redaction verification.

Các deliverables theo giai đoạn nằm tại [PHASES](PHASES.md) và [PLAN](PLAN.md).
