# رقيب (RaQeeb) — Full System Architecture Design
Draft for review — ERD, Data Flow Diagram, RBAC Matrix, Architecture Decisions Record

---

# 1. Full Entity-Relationship Diagram

```mermaid
erDiagram

    %% ============ ORGANIZATION / AUTH ============
    ZONE {
        int zone_id PK
        string name_ar "e.g. district/jurisdiction name"
        string region "manager-level grouping"
    }

    GOVERNORATE {
        int governorate_code PK "1..22, labeled field - NEVER inferred from digit length"
        string name_ar
    }

    APP_USER {
        int user_id PK
        string username
        string password_hash
        string role "enum: traffic_officer | security_officer | manager | super_admin (fixed 4 tiers)"
        int zone_id FK "geographic jurisdiction (ZONE)"
        boolean is_active
        datetime created_at
    }

    %% ============ CAMERAS / MODELS ============
    CAMERA {
        int camera_id PK
        int zone_id FK
        decimal latitude
        decimal longitude
        string location_sensitivity "enum: school | narrow_one_way | normal (defined once per camera)"
        json time_sensitivity_profile "time-of-day coupled with location context"
        string stream_url
        int ring_buffer_seconds "30s rolling circular buffer"
        boolean is_active
    }

    MODEL_VERSION {
        int model_version_id PK
        string model_type "enum: yolo_v8n | crnn_western | crnn_arabic | paddlex_consult | incident_cnn | deepsort"
        string version_tag
        json eval_metrics "e.g. mAP50, exact-match rate"
        datetime deployed_at
        boolean is_active
    }

    THRESHOLD_CONFIG {
        int threshold_config_id PK
        string module "enum: plate_read | blacklist_match | incident_internal | incident_medical (each independently adjustable)"
        decimal auto_pass_threshold
        decimal gray_zone_low "below auto_pass, above gray_zone_low = PaddleX consult"
        int created_by FK "APP_USER (super_admin)"
        datetime effective_from
        boolean is_active
    }

    %% ============ DETECTION / PLATE READING ============
    DETECTION {
        int detection_id PK
        int camera_id FK
        int yolo_model_version_id FK "MODEL_VERSION"
        datetime captured_at
        string frame_ref "local image path - never leaves local infra"
        json bbox
        decimal yolo_confidence
        string plate_color "enum: blue | red | lemon_green | yellow"
        string vehicle_type "derived from plate_color: private | transport | government | taxi (search filter)"
        string sync_status "enum: local_queued | synced (offline-first)"
    }

    PLATE_READ {
        int plate_read_id PK
        int detection_id FK
        int crnn_model_version_id FK "MODEL_VERSION"
        string western_head_read "independent head output"
        decimal western_head_confidence
        string arabic_head_read "independent head output"
        decimal arabic_head_confidence
        string cross_verify_result "enum: agree | disagree_english_won | disagree_escalated"
        string plate_number "final adopted value, labeled field 1-6 digits"
        int governorate_code FK "final adopted value, labeled field 1-22, GOVERNORATE"
        decimal final_confidence "logged at decision time - not reconstructable later"
        int threshold_config_id FK "THRESHOLD_CONFIG in effect at that moment"
        decimal threshold_value_snapshot "immutable copy of the threshold used"
        string decision_path "enum: auto_pass | paddlex_agree_pass | paddlex_disagree_panel | partial_paddlex | partial_suspected | panel_resolved | panel_escalated"
        boolean paddlex_consulted "only when in gray zone - never on every plate"
        string paddlex_read
        boolean paddlex_agrees
        string read_status "enum: full | partial_plate_only | partial_gov_only | failed"
        datetime created_at
    }

    %% ============ BLACKLIST / MATCHING ============
    BLACKLIST_ENTRY {
        int blacklist_id PK
        int governorate_code FK,UK "part 1 of COMPOSITE UNIQUE uq_blacklist_gov_plate (governorate_code, plate_number)"
        string plate_number UK "part 2 of COMPOSITE UNIQUE uq_blacklist_gov_plate - never matched alone"
        string reason
        string vehicle_type "optional filter field"
        int added_by FK "APP_USER (security_officer)"
        datetime added_at
        boolean is_active
    }

    BLACKLIST_MATCH {
        int match_id PK
        int plate_read_id FK
        int blacklist_id FK
        string match_type "enum: confirmed_full | suspected_partial (distinct visual tag in UI)"
        int match_latency_ms "target under 50ms - measured and stored"
        datetime matched_at
        datetime alert_sent_at "pushed automatically - officer never searches manually"
    }

    %% ============ HUMAN REVIEW PANEL ============
    REVIEW_PANEL {
        int panel_id PK
        int plate_read_id FK
        string permission_tier "single tier - all 3 reviewers at SAME tier"
        string status "enum: open | resolved_2of3 | escalated_all_disagree"
        string adopted_plate_number
        int adopted_governorate_code
        string escalated_to_tier "next-higher tier when all 3 disagree"
        datetime created_at
        datetime resolved_at
    }

    PANEL_ASSIGNMENT {
        int assignment_id PK
        int panel_id FK
        int reviewer_id FK "APP_USER - exactly 3 rows per panel, not broadcast"
        datetime assigned_at
    }

    REVIEWER_VERIFICATION {
        int verification_id PK
        int assignment_id FK
        string submitted_plate_number "hidden from other reviewers until own submission"
        int submitted_governorate_code
        string source_image_ref "stored WITH the reading - future training data"
        boolean exported_for_training "fed back into periodic retraining"
        datetime submitted_at
    }

    %% ============ VIOLATIONS / SEVERITY ============
    SEVERITY_WEIGHT_CONFIG {
        int weight_config_id PK
        int version_number "immutable version - logged on every violation"
        json weights "congestion, flow_impact, location, time_x_location + extensible factors"
        int approved_by FK "APP_USER (manager) - human-reviewed update, never auto-learned"
        int previous_version_id FK "self-reference, version chain"
        string change_note
        datetime effective_from
        boolean is_active
    }

    VIOLATION {
        int violation_id PK
        int detection_id FK
        int camera_id FK
        int zone_id FK "drives officer geographic visibility"
        string violation_type "e.g. wrong_direction"
        decimal severity_score "continuous score, not binary"
        int weight_config_id FK "EXACT version in effect when scored"
        decimal congestion_factor "auto: vehicle count + avg speed in frame"
        decimal flow_impact_factor "DeepSORT: did nearby vehicles stop/swerve"
        decimal location_factor "camera location_sensitivity"
        decimal time_location_factor "time coupled with location"
        json extra_factors "extensible - factors not yet specified"
        string status "enum: open | acknowledged | closed"
        datetime occurred_at
    }

    %% ============ INCIDENTS ============
    INCIDENT {
        int incident_id PK
        int camera_id FK
        int cnn_model_version_id FK "MODEL_VERSION (incident_cnn)"
        datetime occurred_at
        decimal motion_anomaly_score "stage 1: fast filter"
        decimal cnn_confidence "stage 2: video classifier"
        int internal_threshold_config_id FK "THRESHOLD_CONFIG (lower - police)"
        int medical_threshold_config_id FK "THRESHOLD_CONFIG (higher - medical)"
        int alert_latency_ms "target under 5000ms, measured"
        string status "enum: alerting | en_route | closed"
        datetime closed_at
    }

    INCIDENT_CLIP {
        int clip_id PK
        int incident_id FK
        string low_res_link "instantly-opening link, compressed - decision tool not archive"
        string full_res_local_path "full-quality original stays local"
        int pre_seconds "10 (from 30s ring buffer)"
        int post_seconds "10"
        datetime retention_expires_at
        datetime deleted_at "auto-delete after case close or retention period"
    }

    INCIDENT_VEHICLE {
        int incident_vehicle_id PK
        int incident_id FK
        int plate_read_id FK "nullable - failed ALPR never discards the incident"
    }

    INCIDENT_ACK {
        int ack_id PK
        int incident_id FK
        int user_id FK "everyone in camera zone regardless of role"
        datetime acknowledged_at "who acknowledged and when - audit-logged"
    }

    %% ============ EMERGENCY RESPONSE / NOTIFICATION ============
    RESPONDER_ENTITY {
        int entity_id PK
        string name
        string entity_type "DATA distinction only: police_station | hospital | health_center - NEVER branched on in code"
        decimal latitude
        decimal longitude
        string channel_type FK "enum: internal_dashboard | web_portal | sms | rest_api | mock - selects adapter via registry"
        json channel_config "address / number / endpoint - everything needed to deliver"
        string api_key_hash "per-entity auth key for POST /api/v1/incident-alert"
        string availability_status
        int created_by FK "APP_USER (super_admin) - adding entity = one row, no code change"
    }

    NOTIFICATION_CHANNEL_CONFIG {
        int channel_config_id PK
        string channel_type UK "adapter registry key"
        string adapter_name "InternalDashboardChannel | WebPortalChannel | SmsChannel | RestApiChannel | MockChannel"
        boolean is_activated "only internal_dashboard active now; mock wired for external path testing"
        json config_schema
    }

    ESCALATION_ATTEMPT {
        int attempt_id PK
        int incident_id FK
        int entity_id FK "RESPONDER_ENTITY - single nearest, sequential not broadcast"
        int sequence_number "1 = nearest, then next"
        datetime sent_at
        int timer_seconds "60-90"
        string ack_state "enum: pending | en_route | busy_declined | no_response_timeout"
        datetime acknowledged_at
        datetime reassigned_at "prior entity notified of reassignment"
        string neutral_log "Sent/Delivered/Acknowledged/Reassigned phrasing - evidence-grade, no judgment"
    }

    DELIVERY_RECEIPT {
        int receipt_id PK
        int attempt_id FK
        string channel_type "which adapter produced it"
        boolean delivered "distinguishes never-delivered from delivered-but-unacknowledged"
        datetime delivered_at
        string message_id "uniform shape from every adapter"
        string failure_reason
    }

    %% ============ AUDIT / OFFLINE SYNC ============
    AUDIT_LOG {
        int audit_id PK
        int user_id FK "nullable for system-initiated events"
        string action_type "lookup | blacklist_add | clip_open | ack | config_change | login | panel_submit ..."
        string target_table
        int target_id
        json decision_context "confidence, threshold in effect, path taken - captured AT decision time"
        string ip_address
        datetime created_at "append-only, mandatory - no use without trace"
    }

    SYNC_QUEUE {
        int queue_id PK
        string edge_node_id "camera-site edge device"
        string payload_type
        json payload
        datetime queued_at
        datetime synced_at
        string sync_status "enum: queued | syncing | synced | conflict"
    }

    %% ============ RELATIONSHIPS ============
    ZONE ||--o{ APP_USER : "assigns jurisdiction"
    ZONE ||--o{ CAMERA : "contains"
    ZONE ||--o{ VIOLATION : "scopes visibility"
    GOVERNORATE ||--o{ BLACKLIST_ENTRY : "code part of composite key"
    GOVERNORATE ||--o{ PLATE_READ : "read governorate"

    CAMERA ||--o{ DETECTION : "captures"
    CAMERA ||--o{ INCIDENT : "detects"
    MODEL_VERSION ||--o{ DETECTION : "yolo version"
    MODEL_VERSION ||--o{ PLATE_READ : "crnn version"
    MODEL_VERSION ||--o{ INCIDENT : "classifier version"

    DETECTION ||--o| PLATE_READ : "is read as"
    DETECTION ||--o| VIOLATION : "may constitute"
    THRESHOLD_CONFIG ||--o{ PLATE_READ : "threshold in effect"
    THRESHOLD_CONFIG ||--o{ INCIDENT : "internal + medical thresholds"

    PLATE_READ ||--o{ BLACKLIST_MATCH : "matched via"
    BLACKLIST_ENTRY ||--o{ BLACKLIST_MATCH : "hit by"
    APP_USER ||--o{ BLACKLIST_ENTRY : "added by (security officer)"

    PLATE_READ ||--o| REVIEW_PANEL : "escalates to"
    REVIEW_PANEL ||--|{ PANEL_ASSIGNMENT : "exactly 3 same-tier"
    APP_USER ||--o{ PANEL_ASSIGNMENT : "reviews"
    PANEL_ASSIGNMENT ||--o| REVIEWER_VERIFICATION : "independent submission"

    SEVERITY_WEIGHT_CONFIG ||--o{ VIOLATION : "scored under version"
    SEVERITY_WEIGHT_CONFIG ||--o| SEVERITY_WEIGHT_CONFIG : "supersedes"
    APP_USER ||--o{ SEVERITY_WEIGHT_CONFIG : "approved by (manager)"

    INCIDENT ||--|| INCIDENT_CLIP : "documented by"
    INCIDENT ||--o{ INCIDENT_VEHICLE : "involves"
    PLATE_READ ||--o{ INCIDENT_VEHICLE : "identifies (optional)"
    INCIDENT ||--o{ INCIDENT_ACK : "acknowledged by zone users"
    APP_USER ||--o{ INCIDENT_ACK : "acknowledges"

    INCIDENT ||--o{ ESCALATION_ATTEMPT : "escalates sequentially"
    RESPONDER_ENTITY ||--o{ ESCALATION_ATTEMPT : "receives"
    ESCALATION_ATTEMPT ||--o| DELIVERY_RECEIPT : "produces"
    NOTIFICATION_CHANNEL_CONFIG ||--o{ RESPONDER_ENTITY : "channel_type selects adapter"
    APP_USER ||--o{ RESPONDER_ENTITY : "created by (super admin, data-only)"

    APP_USER ||--o{ AUDIT_LOG : "generates trace"
    APP_USER ||--o{ THRESHOLD_CONFIG : "configures (super admin)"
```

**Composite unique index, stated explicitly:** `BLACKLIST_ENTRY` carries `uq_blacklist_gov_plate UNIQUE (governorate_code, plate_number)` — the combined index that serves both uniqueness and the <50ms automatic match. `plate_number` is never indexed or matched alone; `governorate_code` is constrained to the valid range 1..22 (1 or 2 digits) while `plate_number` ranges 1–6 digits — their digit-counts can still coincide (e.g. governorate 12 vs. a 2-digit plate number), so no length-based heuristic is used anywhere to tell the two fields apart.

---

# 2. Data Flow Diagram

```mermaid
flowchart TD

    subgraph EDGE["Edge site (offline-first: local queue, sync on reconnect, nothing leaves local infrastructure)"]
        CAM["Camera stream"]
        RING["30s rolling circular buffer<br/>(per camera, continuous)"]
        QUEUE["Local edge queue<br/>sync to central PostgreSQL on reconnect"]
        CAM --> RING
    end

    subgraph PLATE["Plate reading pipeline (accuracy path, target >= 95%)"]
        YOLO["YOLOv8n plate detector<br/>(frozen, mAP50 99.4%)"]
        COLOR["Plate color classifier<br/>blue/red/green/yellow -> vehicle_type"]
        TRUNK["CRNN shared CNN trunk"]
        AR["Arabic-Indic digits head<br/>(CTC, independent)"]
        EN["Western digits head<br/>(CTC, independent)"]
        XVER["Cross-verification<br/>English weighted higher on disagreement"]
        CONF{"Confidence vs<br/>threshold config<br/>in effect NOW"}
        PADDLE["PaddleX consultation<br/>(isolated Py3.12 venv - called ONLY in gray zone,<br/>never on every plate)"]
        PAGREE{"PaddleX agrees<br/>with CRNN?"}
    end

    CAM --> YOLO
    YOLO --> COLOR
    YOLO --> TRUNK
    TRUNK --> AR
    TRUNK --> EN
    AR --> XVER
    EN --> XVER
    XVER --> CONF
    CONF -- "above auto-pass threshold" --> ACCEPTED["Accepted read<br/>(plate_number + governorate_code)"]
    CONF -- "gray zone" --> PADDLE
    PADDLE --> PAGREE
    PAGREE -- "yes: auto-pass" --> ACCEPTED
    PAGREE -- "no" --> PANEL
    CONF -- "one field failed<br/>(partial read - never dropped)" --> PARTIAL

    subgraph PARTIALFLOW["Partial-read handling (never a firm match, never discarded)"]
        PARTIAL["Partial read:<br/>plate_number OR governorate_code missing"]
        PPADDLE["Automatic PaddleX consult<br/>(immediate, no human step)"]
        PRES{"Resolved?"}
        SUSPECT["Flag: 'اشتباه يحتاج تأكيد بصري'<br/>suspected match + source image,<br/>visually distinct tag/color from confirmed match"]
        PARTIAL --> PPADDLE --> PRES
        PRES -- "yes" --> ACCEPTED
        PRES -- "no" --> SUSPECT
    end

    subgraph MATCH["Blacklist matching (fully automatic, <50ms, Redis-cached composite index)"]
        BLK{"COMPOSITE key lookup:<br/>(governorate_code + plate_number)<br/>never plate_number alone"}
        HIT["Blacklist HIT (confirmed)"]
        NOHIT["No match"]
    end

    ACCEPTED --> BLK
    BLK -- "full match" --> HIT
    BLK -- "none" --> NOHIT
    HIT --> SECALERT["Push alert to security officers<br/>+ live tracking<br/>(officer never searches manually)"]
    SUSPECT --> SECALERT

    subgraph VIO["Violation severity scoring (continuous score, not binary)"]
        DSORT["DeepSORT tracking"]
        FACTORS["Context factors:<br/>congestion (count+speed) / flow impact (stop-swerve) /<br/>sensitive location / time x location"]
        SCORE["Severity score<br/>computed under versioned weight config<br/>(version ID logged on record)"]
        RANKQ["Severity-RANKED queue<br/>officer chooses among violations"]
        DSORT --> FACTORS --> SCORE --> RANKQ
    end
    NOHIT --> DSORT
    RANKQ --> OFFUI["Traffic officer dashboard<br/>(own geographic zone only)"]

    subgraph PANELFLOW["3-person independent review panel (target: <10% of cases escalate)"]
        PANEL["Assign to EXACTLY 3 reviewers<br/>at the SAME permission tier<br/>(not broadcast)"]
        BLIND["Each submits reading independently<br/>others' answers HIDDEN until own submission<br/>(anti-anchoring - same principle as dual-head independence)"]
        VOTE{"2 of 3 agree?"}
        ADOPT["Auto-adopt agreed reading,<br/>close immediately<br/>(third reviewer not needed)"]
        ESCUP["All 3 disagree:<br/>escalate to next-higher permission tier"]
        TRAIN["Store every human reading + source image<br/>-> hard-case training data -> periodic retraining<br/>('a system that learns from its own mistakes')"]
        PANEL --> BLIND --> VOTE
        VOTE -- "yes" --> ADOPT
        VOTE -- "no" --> ESCUP
        BLIND --> TRAIN
    end
    ADOPT --> ACCEPTED

    subgraph INC["Incident detection (SEPARATE fast path - alert first, verify after; latency <= 5s; accuracy >= 85%, recall-first)"]
        MOTION["Stage 1: motion-anomaly filter<br/>sudden speed drop / bbox overlap-collision /<br/>prolonged stillness"]
        CNN["Stage 2: CNN video classifier<br/>on flagged clips only (cuts compute + false alarms)"]
        ITHRESH{"Deliberately LOW internal threshold<br/>(independent config; separate higher<br/>medical-entity threshold)"}
        CLIP["Clip from ring buffer:<br/>10s before + 10s after,<br/>compressed, instantly-opening link<br/>(full-quality original stays local)"]
        ALPR["ALPR pass on involved vehicles<br/>(failure NEVER discards the incident)"]
        INTRUDE["INTRUSIVE alert to ALL roles in camera zone:<br/>sound, cannot dismiss without explicit ack<br/>(bypasses ranked queue entirely)"]
    end

    CAM --> MOTION --> CNN --> ITHRESH
    ITHRESH -- "fires (uncertainty -> send NOW,<br/>verify after)" --> INTRUDE
    RING --> CLIP --> INTRUDE
    CLIP --> ALPR --> INTRUDE

    subgraph RESP["Emergency response protocol (sequential escalation - no broadcast)"]
        NEAREST["Select single NEAREST available ResponderEntity<br/>(abstract - police/hospital/health center is data, not code)"]
        REG["Adapter registry:<br/>entity.channel_type -> adapter<br/>(no if/switch in business logic)"]
        SEND["NotificationChannel.send(entity, payload)<br/>-> uniform DeliveryReceipt"]
        ADP["InternalDashboardChannel (WebSocket - ACTIVE)<br/>WebPortalChannel / SmsChannel / RestApiChannel (ready)<br/>MockChannel (logs instead of sending - e2e tested)"]
        TIMER{"60-90s timer"}
        ACK3{"Ack state?"}
        ENROUTE["'En route': escalation closes,<br/>alert stays visible tagged '[Entity X] en route'"]
        BUSY["'Busy - all units on task':<br/>logged decline, skip timer, next entity"]
        NORESP["Timeout: neutral non-event logged,<br/>next entity + reassignment notice to previous"]
        EVIDENCE["Neutral evidence log:<br/>Sent - Delivered - Acknowledged - Reassigned (+times)<br/>+ transport receipt (never-delivered vs unacknowledged)<br/>available to medical board / judiciary"]
    end

    INTRUDE --> NEAREST --> REG --> SEND --> ADP --> TIMER
    TIMER --> ACK3
    ACK3 -- "en route" --> ENROUTE
    ACK3 -- "busy" --> BUSY --> NEAREST
    ACK3 -- "no response" --> NORESP --> NEAREST
    SEND --> EVIDENCE

    AUDIT[("Append-only AUDIT LOG<br/>every security-relevant step:<br/>confidence + threshold-in-effect + path taken,<br/>captured AT decision time")]
    CONF -.-> AUDIT
    PADDLE -.-> AUDIT
    BLK -.-> AUDIT
    HIT -.-> AUDIT
    SUSPECT -.-> AUDIT
    SCORE -.-> AUDIT
    BLIND -.-> AUDIT
    ITHRESH -.-> AUDIT
    INTRUDE -.-> AUDIT
    SEND -.-> AUDIT
    ACK3 -.-> AUDIT
    CLIP -.->|"who opened the clip"| AUDIT
    QUEUE -.-> AUDIT
    ACCEPTED --> QUEUE
```

---

# 3. RBAC Permissions Matrix

| Action | شرطي المرور<br/>Traffic officer | ضابط الأمن<br/>Security officer | المدير<br/>Manager | المدير الأعلى<br/>Super-admin |
|---|---|---|---|---|
| View violations in own geographic zone | ✅ Allowed | ❌ Denied ¹ | ✅ Allowed (all zones in region) | ✅ Allowed |
| View region-wide reports / statistics | ❌ Denied | ❌ Denied | ✅ Allowed (own region) | ✅ Allowed |
| View blacklist | ❌ Denied (explicit) | ✅ Allowed | ✅ Allowed (read-only, region oversight) | ✅ Allowed |
| Add to blacklist | ❌ Denied (explicit) | ✅ Allowed | ❌ Denied ¹ | ✅ Allowed |
| Receive blacklist-hit alerts (incl. suspected matches) | ❌ Denied | ✅ Allowed | ❌ Denied ¹ | ✅ Allowed |
| View live tracking | ❌ Denied | ✅ Allowed | ❌ Denied ¹ | ✅ Allowed |
| View severity-weight configuration | ❌ Denied | ❌ Denied | ✅ Allowed | ✅ Allowed |
| Adjust severity-weight configuration (new version) | ❌ Denied | ❌ Denied | ✅ Allowed | ✅ Allowed |
| Adjust confidence thresholds (plate / incident-internal / incident-medical) | ❌ Denied | ❌ Denied | ❌ Denied ¹ | ✅ Allowed |
| Manage users (create / deactivate / assign zone) | ❌ Denied | ❌ Denied | ❌ Denied | ✅ Allowed |
| Access audit log | ❌ Denied | ❌ Denied | ❌ Denied | ✅ Allowed |
| Receive incident alerts (own camera zone) ² | ✅ Allowed | ✅ Allowed | ✅ Allowed | ✅ Allowed |
| Acknowledge incident alerts (logged) | ✅ Allowed | ✅ Allowed | ✅ Allowed | ✅ Allowed |
| Open incident clip link (no approval gate; access logged) | ✅ Allowed | ✅ Allowed | ✅ Allowed | ✅ Allowed |
| Add / manage responder entities (data-only operation) | ❌ Denied | ❌ Denied | ❌ Denied | ✅ Allowed |
| Serve on 3-person plate-review panel (at own tier) | ✅ Allowed | ✅ Allowed | ✅ Allowed (incl. escalated cases) | ✅ Allowed (final tier) |
| Filter/search detections by vehicle type (plate color) within own visibility scope | ✅ Allowed | ✅ Allowed | ✅ Allowed | ✅ Allowed |

¹ Least-privilege default: not explicitly granted in the role description, so denied by default; adjustable per deployment policy by super-admin without changing the 4-tier model.
² Deliberate exception to role-scoping: incident alerts reach everyone in the camera's zone regardless of role, since it's a public-safety matter. Every action above writes to the audit log.

---

# 4. Architecture Decisions Record (for `docs/decisions.md`)

## 1. Authentication & RBAC
- **AD-1.1 — Four fixed roles (traffic officer, security officer, manager, super-admin), RBAC + JWT.** Fixed tiers match the real organizational hierarchy and keep the panel-escalation ladder well-defined.
- **AD-1.2 — Traffic officers see violations only in their own geographic zone; no blacklist access.** Jurisdiction-scoping enforces need-to-know.
- **AD-1.3 — Security officers own blacklist writes, blacklist-hit alerts, and live tracking.** Wanted-vehicle handling is a security function; separating write authority creates accountability.
- **AD-1.4 — Managers oversee a full region and adjust severity-scoring weights (versioned).** Weight changes are a policy decision, so they sit with regional management.
- **AD-1.5 — Super-admin holds user management, audit-log access, threshold configs, and responder-entity administration.** Concentrating configuration authority keeps every policy change traceable to a person.
- **AD-1.6 — Mandatory append-only audit log for every security-relevant query/lookup.** Stated ethical requirement: no use of the system without an auditable trace.
- **AD-1.7 — Incident alerts are exempt from role-scoping: everyone in the camera's zone receives them.** Public safety outranks role boundaries; acknowledgments are still audit-logged.

## 2. Database & Blacklist Matching
- **AD-2.1 — Matching key is the COMPOSITE (governorate_code, plate_number), never plate_number alone; enforced by combined unique index `uq_blacklist_gov_plate`.** The same plate_number legitimately exists in different governorates; matching on number alone would wrongly flag innocent drivers.
- **AD-2.2 — governorate_code is constrained to its true valid range 1..22 (1 or 2 digits); plate_number ranges 1–6 digits; the two are separately labeled source fields, and NO length-based disambiguation is used anywhere between them.** Their digit-counts can still coincide (e.g. governorate 12 vs. a 2-digit plate number), so length can never be used to tell them apart — but the DB-level check constraint on governorate_code must be `1..22`, not merely "1-6 digits," or the schema would silently accept impossible governorate values.
- **AD-2.3 — Matching is fully automatic with a <50ms target (composite index + Redis hot cache); officer receives the result, never searches manually.** Manual lookup adds latency and undermines the audit guarantee.
- **AD-2.4 — Partial reads are never dropped and never treated as firm matches: auto-routed to PaddleX consultation immediately, and if still unresolved shown as "⚠ اشتباه يحتاج تأكيد بصري" with source image, visually distinct from a confirmed match.** Dropping loses real hits; firm-matching creates false accusations.
- **AD-2.5 — Vehicle type is derived from plate color only, stored as a field and exposed as a search filter.** Color classification is more robust than text reading and legally encodes the class.
- **AD-2.6 — Every automated decision logs, at decision time: confidence value, threshold in effect, and path taken.** These facts cannot be reconstructed later.
- **AD-2.7 — Threshold configs are versioned per module and independently adjustable.** Modules have opposite error-cost profiles.

## 3. Plate Reading & Confidence-Aware Escalation
- **AD-3.1 — YOLOv8n detector is done and frozen (mAP50 99.4%); not redesigned.**
- **AD-3.2 — Custom CRNN with shared CNN trunk and two fully independent heads (Arabic-Indic, Western digits), CTC loss; strict build order: English head first (current baseline 21.2% exact-match on 1011 plates, after v2 tuning) → Arabic head → cross-verification with English weighted higher on disagreement.** Independent heads produce two genuinely uncorrelated readings, enabling real cross-verification.
- **AD-3.3 — PaddleOCR/PaddleX demoted to secondary "consultation" layer in an isolated Python 3.12 venv.** Python 3.13 blocked PaddleX's onnx/tokenizers build; isolation revives its value without contaminating the main environment.
- **AD-3.4 — PaddleX is consulted ONLY when CRNN confidence is in the gray zone, never on every plate.** Graduated-escalation principle applied to models.
- **AD-3.5 — Ambiguous reads go to a panel of EXACTLY 3 employees at the SAME permission tier — not broadcast.** Broadcasting recreates the "ignored alert" problem via diffusion of responsibility.
- **AD-3.6 — Reviewers' answers are hidden until each submits independently.** Visible answers anchor later reviewers — same independence-then-compare principle as the CRNN dual heads.
- **AD-3.7 — 2-of-3 agreement auto-adopts and closes immediately; 3-way disagreement escalates to the next-higher tier.**
- **AD-3.8 — Every human reading is stored with its source image and periodically exported as retraining data.** "A system that learns from its own mistakes."

## 4. Violation Severity
- **AD-4.1 — Severity is a continuous SCORE, not binary; officers see violations ranked by severity.** Binary alerts would generate thousands of daily notifications officers would ignore within a week.
- **AD-4.2 — Scoring factors describe CONTEXT, not the vehicle: congestion (auto-measured), flow impact (DeepSORT: did nearby vehicles stop/swerve), sensitive location (per camera), time-of-day coupled with location.** Context determines actual danger.
- **AD-4.3 — Weights: fixed initial values with periodic HUMAN-REVIEWED updates; automatic learning from officer behavior is deliberately rejected.** Auto-learning would institutionalize officer bias.
- **AD-4.4 — Every violation record stores the exact weight-config VERSION it was scored under.** Otherwise violations months apart are silently compared under different criteria.
- **AD-4.5 — Scoring formula/weights adjustable from admin panel, extensible to future factors.** Policy tuning must not require a redeploy.

## 5. Incident Detection
- **AD-5.1 — Incidents are fully separate from violations, own alert path, never enter the severity-ranked queue.** "Golden hour" human-safety dimension must interrupt, not wait in queue.
- **AD-5.2 — Intrusive alert: full-screen interrupt, sound, dismissible only by explicit acknowledgment; target latency ≤5 seconds from occurrence.** *(matches the submitted proposal — corrected from an earlier internal draft that mistakenly tightened this to 3s)*
- **AD-5.3 — Escalation is INVERTED vs. plates/violations: uncertainty → send immediately, verify after. Threshold deliberately low/sensitive — a documented deliberate decision.** False alarm costs a minute; missed incident costs lives.
- **AD-5.4 — Hybrid two-stage detection: fast motion-anomaly filter → CNN video classifier only on flagged clips.** Reduces compute cost and false-alarm rate together.
- **AD-5.5 — Alert package includes clip, location, timestamp, and involved plates via on-demand ALPR — failed plate read NEVER discards the incident.**
- **AD-5.6 — Incident alerts reach EVERYONE in the camera's zone regardless of role; acknowledgments audit-logged.**
- **AD-5.7 — Classifier trained on general foreign/public datasets (no labeled Yemeni incident data) — documented domain gap; threshold independently adjustable, recalibration expected post-deployment.**
- **AD-5.8 — Target incident classification accuracy ≥85%, deliberately below the ≥95% plate-reading target.** *(matches the submitted proposal — corrected from an earlier internal draft that mistakenly raised this to 90%)* Prioritizes recall over precision.

## 6. Emergency Response Protocol
- **AD-6.1 — Abstract `ResponderEntity`: no structural distinction between police/hospital/health center — `entity_type` is a DATA field; business logic never branches on it.** Adding a hospital later = one table row, not a code change.
- **AD-6.2 — Escalation is SEQUENTIAL to the single nearest entity, 60–90s timer; on expiry moves to next entity, notifies previous of reassignment.** Broadcasting causes diffusion of responsibility.
- **AD-6.3 — Three acknowledgment states: "En route" (closes escalation, alert stays visible tagged), "Busy" (logged decline, immediate advance), timer expiry (logged neutral non-event, advance).**
- **AD-6.4 — System documents, never judges: neutral evidence log (Sent/Delivered/Acknowledged/Reassigned + times) plus transport-level delivery receipt; producible to medical board/judiciary.**
- **AD-6.5 — Per-camera 30s rolling circular buffer; incident clip = 10s before + 10s after.** *(final split — supersedes an earlier 15+5 draft)*
- **AD-6.6 — Clip is deliberately low-quality/compressed, served as instantly-opening link; full-quality original stays local.** Decision-making tool, not archive; Yemen's weak internet makes compression a hard requirement.
- **AD-6.7 — No approval gate on clip access; every open audit-logged; auto-deletion after case closure or retention period.**
- **AD-6.8 — Two independent threshold fields: internal (police) lower, medical-entity higher.** False internal alarm costs a minute; false medical alarm dispatches an ambulance unnecessarily.
- **AD-6.9 — Readiness, not connection: full external send path implemented end-to-end against a MockChannel dispatcher; only the real receiving endpoint is absent. Documented `POST /api/v1/incident-alert` endpoint with payload schema + per-entity auth key prepared.** Acceptance standard: integration = "enter data + hand over an API key," zero code changed.

## 7. Extensibility — Adapter Pattern (Notification Channels)
- **AD-7.1 — Single abstract interface `NotificationChannel.send(entity, alert_payload) -> DeliveryReceipt`; core calls `send()` only, never knows channel or receiver identity.**
- **AD-7.2 — Independent adapters: `InternalDashboardChannel` (WebSocket — only one active now), `WebPortalChannel`, `SmsChannel`, `RestApiChannel`, `MockChannel`.**
- **AD-7.3 — Adapter selection is data-driven via a registry keyed on `channel_type`; NO if/switch on entity or channel type in business logic — ever.**
- **AD-7.4 — Every adapter returns the identical `DeliveryReceipt` shape.** Uniform results let escalation logic work identically across every channel.
- **AD-7.5 — Entity row holds everything needed to deliver (`channel_type` + flexible `channel_config`); new code only for a genuinely new channel TYPE, and then only the adapter.** Final criterion: hospital on SMS + another on API + a third on web portal, all via data entry, zero logic changes.

## 8. Offline-First & Deployment
- **AD-8.1 — Offline-first is MANDATORY: local edge queue per camera site, automatic sync on reconnect.** Yemen's power/internet are unstable.
- **AD-8.2 — Zero dependency on external/cloud services; zero data leaves local infrastructure; operates entirely within the national network ("digital sovereignty").**
- **AD-8.3 — Fixed stack: FastAPI, PostgreSQL, Redis, WebSocket, React.js, JWT + HTTPS/SSL, Docker.**
- **AD-8.4 — Model versions are first-class records; every detection/read/incident references the model version that produced it; panel corrections feed periodic retraining.**
