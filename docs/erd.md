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

Composite unique index note: `BLACKLIST_ENTRY` carries `uq_blacklist_gov_plate UNIQUE (governorate_code, plate_number)` — the combined index that serves both uniqueness and the <50ms automatic match. `plate_number` is never indexed or matched alone; `governorate_code` is constrained to the valid range 1..22 (1 or 2 digits) while `plate_number` ranges 1-6 digits — their digit-counts can still coincide (e.g. governorate 12 vs. a 2-digit plate number), so no length-based heuristic is used anywhere to tell the two fields apart.
