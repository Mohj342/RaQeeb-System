# رقيب (RaQeeb) — التصميم المعماري الكامل للنظام
مسوّدة للمراجعة — مخطط الكيانات والعلاقات، مخطط تدفق البيانات، مصفوفة الصلاحيات، وسجل القرارات المعمارية

> **النسخة الثانية — مُصحّحة.** طُبِّقت ثلاثة تصحيحات على النسخة الأولى:
> 1. **خط أساس CRNN:** ٧.٣٪ ← **٢١.٢٪** (بعد ضبط الإصدار الثاني).
> 2. **أرقام الحوادث أُعيدت لمطابقة المقترح المُسلَّم:** زمن التنبيه ٣ ← **٥ ثوانٍ**، ودقة التصنيف ٩٠٪ ← **٨٥٪**.
> 3. **قيد رقم المحافظة:** «١–٦ خانات» ← **`1..22`** على مستوى قاعدة البيانات.

---

# ١. مخطط الكيانات والعلاقات (ERD)

![مخطط الكيانات والعلاقات](v2_erd_final.png)

<details>
<summary>كود المخطط (mermaid) — للتعديل أو إعادة التوليد</summary>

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

</details>

## تفصيل الجداول

## أ) التنظيم والصلاحيات

**ZONE — النطاق الجغرافي**
- `zone_id` مفتاح أساسي
- `name_ar` اسم المديرية/النطاق
- `region` التجميع على مستوى المدير

**GOVERNORATE — المحافظة**
- `governorate_code` مفتاح أساسي (١..٢٢) — **حقل موسوم، لا يُستنتج أبدًا من عدد الخانات**
- `name_ar` اسم المحافظة

**APP_USER — مستخدم النظام**
- `user_id` مفتاح أساسي
- `username` اسم المستخدم
- `password_hash` كلمة المرور مشفّرة
- `role` الدور — أربع طبقات ثابتة: شرطي مرور | ضابط أمن | مدير | مدير أعلى
- `zone_id` النطاق الجغرافي (مفتاح خارجي)
- `is_active` نشط أم لا
- `created_at` تاريخ الإنشاء

## ب) الكاميرات والنماذج

**CAMERA — الكاميرا**
- `camera_id` مفتاح أساسي
- `zone_id` النطاق
- `latitude` / `longitude` الإحداثيات
- `location_sensitivity` حساسية الموقع: مدرسة | طريق أحادي ضيّق | عادي (يُعرَّف مرة واحدة لكل كاميرا)
- `time_sensitivity_profile` ملف الوقت مقترنًا بسياق الموقع (JSON)
- `stream_url` رابط البث
- `ring_buffer_seconds` حجم المخزن الدائري (٣٠ ثانية)
- `is_active` نشطة أم لا

**MODEL_VERSION — إصدار النموذج**
- `model_version_id` مفتاح أساسي
- `model_type` النوع: yolo_v8n | crnn_western | crnn_arabic | paddlex_consult | incident_cnn | deepsort
- `version_tag` وسم الإصدار
- `eval_metrics` مقاييس التقييم (mAP50، نسبة التطابق الكامل...)
- `deployed_at` تاريخ النشر
- `is_active` نشط أم لا

**THRESHOLD_CONFIG — إعدادات العتبات**
- `threshold_config_id` مفتاح أساسي
- `module` الوحدة: قراءة اللوحة | مطابقة القائمة السوداء | حادث-داخلي | حادث-طبي (**كل واحدة قابلة للضبط باستقلال**)
- `auto_pass_threshold` عتبة المرور التلقائي
- `gray_zone_low` حدّ المنطقة الرمادية (تحت المرور التلقائي وفوق هذا الحد = استشارة PaddleX)
- `created_by` من أنشأها (المدير الأعلى)
- `effective_from` سارية من
- `is_active` نشطة أم لا

## ج) الكشف وقراءة اللوحات

**DETECTION — الكشف**
- `detection_id` مفتاح أساسي
- `camera_id` الكاميرا
- `yolo_model_version_id` إصدار نموذج YOLO
- `captured_at` وقت الالتقاط
- `frame_ref` مسار الصورة **محليًا — لا تغادر البنية التحتية المحلية أبدًا**
- `bbox` صندوق الإحاطة
- `yolo_confidence` ثقة الكشف
- `plate_color` لون اللوحة: أزرق | أحمر | أخضر ليموني | أصفر
- `vehicle_type` نوع المركبة **مشتق من اللون**: خصوصي | نقل | حكومي | أجرة (مرشّح بحث)
- `sync_status` حالة المزامنة: مُدرج محليًا | متزامن (offline-first)

**PLATE_READ — قراءة اللوحة**
- `plate_read_id` مفتاح أساسي
- `detection_id` الكشف المرتبط
- `crnn_model_version_id` إصدار نموذج CRNN
- `western_head_read` **قراءة الرأس الإنجليزي — مخرج مستقل**
- `western_head_confidence` ثقته
- `arabic_head_read` **قراءة الرأس العربي — مخرج مستقل**
- `arabic_head_confidence` ثقته
- `cross_verify_result` نتيجة التحقق المتبادل: اتفقا | اختلفا-فاز الإنجليزي | اختلفا-صُعِّد
- `plate_number` القيمة النهائية المعتمدة (حقل موسوم، ١–٦ خانات)
- `governorate_code` رقم المحافظة النهائي المعتمد (حقل موسوم، ١..٢٢)
- `final_confidence` **الثقة النهائية — تُسجَّل لحظة القرار، غير قابلة لإعادة البناء لاحقًا**
- `threshold_config_id` إعداد العتبة الساري وقتها
- `threshold_value_snapshot` **نسخة ثابتة من قيمة العتبة المستخدمة**
- `decision_path` المسار المسلوك: مرور تلقائي | اتفق PaddleX فمرّ | اختلف PaddleX فذهب للجنة | جزئي-PaddleX | جزئي-اشتباه | حُسم باللجنة | صُعِّد من اللجنة
- `paddlex_consulted` هل استُشير PaddleX (**فقط في المنطقة الرمادية — لا على كل لوحة**)
- `paddlex_read` قراءته
- `paddlex_agrees` هل وافق
- `read_status` حالة القراءة: كاملة | لوحة فقط | محافظة فقط | فشلت
- `created_at` وقت الإنشاء

## د) القائمة السوداء والمطابقة

**BLACKLIST_ENTRY — سجل مركبة مطلوبة**
- `blacklist_id` مفتاح أساسي
- `governorate_code` **الجزء ١ من المفتاح الفريد المركّب**
- `plate_number` **الجزء ٢ من المفتاح الفريد المركّب — لا يُطابَق وحده أبدًا**
- `reason` السبب (مسروقة، مطلوبة، قيد التحقيق)
- `vehicle_type` حقل ترشيح اختياري
- `added_by` من أضافها (ضابط الأمن)
- `added_at` تاريخ الإضافة
- `is_active` نشط

**BLACKLIST_MATCH — نتيجة المطابقة**
- `match_id` مفتاح أساسي
- `plate_read_id` القراءة
- `blacklist_id` السجل المطابق
- `match_type` النوع: تطابق تام مؤكّد | اشتباه جزئي (**وسم بصري مختلف في الواجهة**)
- `match_latency_ms` **زمن المطابقة — الهدف أقل من ٥٠ms، يُقاس ويُخزَّن**
- `matched_at` وقت المطابقة
- `alert_sent_at` وقت إرسال التنبيه (**يُدفع تلقائيًا — الموظف لا يبحث يدويًا أبدًا**)

## هـ) لجنة المراجعة البشرية

**REVIEW_PANEL — اللجنة**
- `panel_id` مفتاح أساسي
- `plate_read_id` القراءة موضع المراجعة
- `permission_tier` **طبقة واحدة — الثلاثة كلهم من نفس الطبقة**
- `status` الحالة: مفتوحة | حُسمت باتفاق ٢ من ٣ | صُعِّدت (اختلف الثلاثة)
- `adopted_plate_number` الرقم المعتمد
- `adopted_governorate_code` المحافظة المعتمدة
- `escalated_to_tier` الطبقة الأعلى عند اختلاف الجميع
- `created_at` / `resolved_at`

**PANEL_ASSIGNMENT — التكليف**
- `assignment_id` مفتاح أساسي
- `panel_id` اللجنة
- `reviewer_id` المراجع — **ثلاثة صفوف بالضبط لكل لجنة، لا بثّ جماعي**
- `assigned_at` وقت التكليف

**REVIEWER_VERIFICATION — قراءة المراجع**
- `verification_id` مفتاح أساسي
- `assignment_id` التكليف
- `submitted_plate_number` **مخفيّ عن بقية المراجعين حتى يُرسل كلٌّ قراءته**
- `submitted_governorate_code` المحافظة المُدخلة
- `source_image_ref` **الصورة تُخزَّن مع القراءة — بيانات تدريب مستقبلية**
- `exported_for_training` هل صُدِّرت لإعادة التدريب الدورية
- `submitted_at` وقت الإرسال

## و) المخالفات ودرجة الخطورة

**SEVERITY_WEIGHT_CONFIG — إعدادات أوزان الخطورة**
- `weight_config_id` مفتاح أساسي
- `version_number` **رقم إصدار ثابت — يُسجَّل على كل مخالفة**
- `weights` الأوزان: الازدحام، الأثر على الحركة، الموقع، الوقت×الموقع + عوامل قابلة للتوسّع
- `approved_by` من اعتمدها (مدير) — **تحديث بمراجعة بشرية، لا تعلّم تلقائي أبدًا**
- `previous_version_id` الإصدار السابق (سلسلة إصدارات)
- `change_note` ملاحظة التغيير
- `effective_from` سارية من
- `is_active` نشطة

**VIOLATION — المخالفة**
- `violation_id` مفتاح أساسي
- `detection_id` / `camera_id` / `zone_id` (**النطاق يحدّد ما يراه الشرطي**)
- `violation_type` النوع (مثلًا: سير عكس الاتجاه)
- `severity_score` **درجة خطورة مستمرة، لا ثنائية**
- `weight_config_id` **إصدار الأوزان المستخدم بالضبط وقت الحساب**
- `congestion_factor` عامل الازدحام (تلقائي: عدد المركبات + متوسط السرعة)
- `flow_impact_factor` الأثر على الحركة (من DeepSORT: هل توقّفت مركبات أو انحرفت)
- `location_factor` عامل حساسية الموقع
- `time_location_factor` الوقت مقترنًا بالموقع
- `extra_factors` عوامل إضافية قابلة للتوسّع
- `status` الحالة: مفتوحة | أُقرّت | مغلقة
- `occurred_at` وقت الوقوع

## ز) الحوادث

**INCIDENT — الحادث**
- `incident_id` مفتاح أساسي
- `camera_id` الكاميرا
- `cnn_model_version_id` إصدار مصنّف الحوادث
- `occurred_at` وقت الوقوع
- `motion_anomaly_score` **المرحلة ١: مرشّح سريع لشذوذ الحركة**
- `cnn_confidence` **المرحلة ٢: ثقة مصنّف الفيديو**
- `internal_threshold_config_id` **العتبة الداخلية (أدنى — للشرطة)**
- `medical_threshold_config_id` **العتبة الطبية (أعلى — للجهات الصحية)**
- `alert_latency_ms` زمن التنبيه — الهدف أقل من ٥٠٠٠ms، يُقاس
- `status` الحالة: يُنبَّه | في الطريق | مغلق
- `closed_at` وقت الإغلاق

**INCIDENT_CLIP — مقطع الحادث**
- `clip_id` مفتاح أساسي
- `incident_id` الحادث
- `low_res_link` **رابط مضغوط يفتح فورًا — أداة قرار لا أرشيف**
- `full_res_local_path` **الأصل عالي الجودة يبقى محليًا**
- `pre_seconds` ١٠ ثوانٍ قبل (من المخزن الدائري ٣٠ ثانية)
- `post_seconds` ١٠ ثوانٍ بعد
- `retention_expires_at` انتهاء مدة الاحتفاظ
- `deleted_at` **حذف تلقائي بعد إغلاق الحالة أو انتهاء المدة**

**INCIDENT_VEHICLE — المركبات المتورطة**
- `incident_vehicle_id` مفتاح أساسي
- `incident_id` الحادث
- `plate_read_id` القراءة — **يقبل القيمة الفارغة: فشل قراءة اللوحة لا يُلغي الحادث أبدًا**

**INCIDENT_ACK — إقرار استلام الحادث**
- `ack_id` مفتاح أساسي
- `incident_id` الحادث
- `user_id` **كل من في نطاق الكاميرا بصرف النظر عن الدور**
- `acknowledged_at` **من أقرّ ومتى — مسجَّل في سجل التدقيق**

## ح) الاستجابة الطارئة والإشعارات

**RESPONDER_ENTITY — جهة الاستجابة**
- `entity_id` مفتاح أساسي
- `name` الاسم
- `entity_type` **تمييز بيانات فقط: مركز شرطة | مستشفى | مركز صحي — لا يُتفرّع عليه في الكود أبدًا**
- `latitude` / `longitude` الإحداثيات
- `channel_type` نوع القناة: لوحة داخلية | بوابة ويب | SMS | REST API | تجريبي — **يختار المحوّل عبر السجل**
- `channel_config` بيانات التوصيل (عنوان/رقم/نقطة نهاية)
- `api_key_hash` مفتاح مصادقة خاص بكل جهة
- `availability_status` حالة التوفّر
- `created_by` المدير الأعلى — **إضافة جهة = صفّ واحد، بلا تعديل كود**

**NOTIFICATION_CHANNEL_CONFIG — سجل المحوّلات**
- `channel_config_id` مفتاح أساسي
- `channel_type` مفتاح السجل
- `adapter_name` اسم المحوّل
- `is_activated` **الداخلي فقط مُفعَّل الآن؛ التجريبي موصول لاختبار المسار الخارجي**
- `config_schema` مخطط الإعدادات

**ESCALATION_ATTEMPT — محاولة التصعيد**
- `attempt_id` مفتاح أساسي
- `incident_id` الحادث
- `entity_id` الجهة — **الأقرب وحدها، تسلسلي لا بثّ جماعي**
- `sequence_number` ١ = الأقرب، ثم التالية
- `sent_at` وقت الإرسال
- `timer_seconds` المهلة ٦٠–٩٠ ثانية
- `ack_state` الحالة: منتظر | في الطريق | مشغول-اعتذر | لا رد-انتهت المهلة
- `acknowledged_at` وقت الإقرار
- `reassigned_at` **وقت الإحالة — الجهة السابقة تُشعَر بالإحالة**
- `neutral_log` **سجل محايد بصياغة: أُرسل / سُلّم / أُقرّ / أُحيل — بمستوى دليل، بلا حكم**

**DELIVERY_RECEIPT — إيصال التسليم**
- `receipt_id` مفتاح أساسي
- `attempt_id` المحاولة
- `channel_type` أي محوّل أنتجه
- `delivered` **يميّز «لم يصل» عن «وصل ولم يُقرّ»**
- `delivered_at` وقت التسليم
- `message_id` **بنية موحّدة من كل المحوّلات**
- `failure_reason` سبب الفشل

## ط) التدقيق والمزامنة

**AUDIT_LOG — سجل التدقيق**
- `audit_id` مفتاح أساسي
- `user_id` المستخدم (يقبل الفراغ للأحداث النظامية)
- `action_type` نوع الإجراء: استعلام | إضافة للقائمة السوداء | فتح مقطع | إقرار | تغيير إعداد | دخول | إرسال قراءة لجنة...
- `target_table` / `target_id` الهدف
- `decision_context` **سياق القرار: الثقة، العتبة السارية، المسار المسلوك — يُلتقط لحظة القرار**
- `ip_address` عنوان الجهاز
- `created_at` **إلحاقي فقط، إلزامي — لا استخدام للنظام بلا أثر**

**SYNC_QUEUE — طابور المزامنة**
- `queue_id` مفتاح أساسي
- `edge_node_id` جهاز الطرف عند موقع الكاميرا
- `payload_type` / `payload` الحمولة
- `queued_at` / `synced_at`
- `sync_status` الحالة: مُدرج | يُزامَن | متزامن | تعارض

> **الفهرس الفريد المركّب:** جدول القائمة السوداء يحمل `UNIQUE (governorate_code, plate_number)` — الفهرس المشترك الذي يخدم التفرّد والمطابقة التلقائية تحت ٥٠ms معًا. **رقم اللوحة لا يُفهرس ولا يُطابَق وحده أبدًا**؛ و`governorate_code` **مقيَّد بالمدى الصحيح ١..٢٢** (خانة أو خانتان) بينما `plate_number` مداه ١–٦ خانات — **وقد يتطابق عدد خاناتهما** (مثلًا محافظة ١٢ مقابل رقم لوحة من خانتين)، **فلا يُستخدم الطول أبدًا للتمييز بينهما في أي مكان**.

---

# ٢. مخطط تدفق البيانات

![مخطط تدفق البيانات](v2_dfd_final.png)

<details>
<summary>كود المخطط (mermaid) — للتعديل أو إعادة التوليد</summary>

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

</details>

## الشرح التفصيلي

## موقع الطرف (offline-first)
طابور محلي، مزامنة عند عودة الاتصال، ولا شيء يغادر البنية المحلية.
- بث الكاميرا ← **مخزن دائري ٣٠ ثانية** (لكل كاميرا، مستمر)
- طابور محلي يُزامَن مع PostgreSQL المركزية عند عودة الاتصال

## مسار قراءة اللوحة (الهدف ≥ ٩٥٪)

```
الكاميرا
   ├──> YOLOv8n كاشف اللوحة (مجمَّد، mAP50 = 99.4%)
   │        ├──> مصنّف لون اللوحة ──> نوع المركبة
   │        └──> جذع CNN المشترك
   │                 ├──> رأس الأرقام العربية (CTC، مستقل)
   │                 └──> رأس الأرقام الإنجليزية (CTC، مستقل)
   │                          └──> التحقق المتبادل
   │                               (الإنجليزي مرجَّح أعلى عند الاختلاف)
   │                                    └──> مقارنة بالعتبة السارية الآن
   │                                         ├── فوق عتبة المرور ──> قراءة مقبولة
   │                                         ├── منطقة رمادية ──> استشارة PaddleX
   │                                         │      (بيئة Py3.12 معزولة —
   │                                         │       تُستدعى في الرمادية فقط،
   │                                         │       لا على كل لوحة)
   │                                         │        ├── وافق ──> قراءة مقبولة
   │                                         │        └── خالف ──> لجنة الثلاثة
   │                                         └── فشل حقل واحد ──> قراءة جزئية
```

**معالجة القراءة الجزئية** (لا تُعامَل كتطابق مؤكّد ولا تُهمَل أبدًا):
قراءة جزئية ← استشارة PaddleX تلقائية فورية (بلا خطوة بشرية) ← إن حُسمت: قراءة مقبولة | إن لم تُحسم: **وسم «⚠ اشتباه يحتاج تأكيدًا بصريًا» مع الصورة المصدر، بلون ووسم مختلفين بصريًا عن التطابق المؤكّد**

**مطابقة القائمة السوداء** (تلقائية بالكامل، أقل من ٥٠ms، فهرس مركّب مع كاش Redis):
بحث بالمفتاح المركّب (المحافظة + الرقم) — **لا بالرقم وحده أبدًا**
- تطابق تام ← **تنبيه يُدفع لضباط الأمن + تتبّع حي** (الضابط لا يبحث يدويًا)
- اشتباه جزئي ← نفس المسار بوسم مختلف
- لا تطابق ← يمرّ لمسار المخالفات

**تسجيل خطورة المخالفة** (درجة مستمرة لا ثنائية):
تتبّع DeepSORT ← عوامل السياق (ازدحام: عدد+سرعة / أثر على الحركة: توقّف-انحراف / موقع حسّاس / وقت×موقع) ← **درجة خطورة تُحسب تحت إصدار أوزان مُرقَّم يُسجَّل على السجل** ← **طابور مرتَّب بالخطورة** ← لوحة شرطي المرور (نطاقه الجغرافي فقط)

**لجنة المراجعة الثلاثية** (الهدف: تصعيد أقل من ١٠٪ من الحالات):
تكليف **ثلاثة بالضبط من نفس الطبقة** (لا بثّ) ← **كلٌّ يرسل قراءته مستقلًّا وإجابات الآخرين مخفيّة حتى يرسل** (منع التأثّر — نفس مبدأ استقلال رأسي CRNN) ← اتفق ٢ من ٣؟ نعم: **تُعتمد وتُغلق فورًا والثالث غير مطلوب** | لا: **تصعيد للطبقة الأعلى**
وبالتوازي: **كل قراءة بشرية + صورتها تُخزَّن ← بيانات حالات صعبة ← إعادة تدريب دورية** («نظام يتغذّى على أخطائه»)

**كشف الحوادث** (مسار سريع منفصل — أنبِه أولًا وتحقّق لاحقًا؛ زمن ≤ ٥ ثوانٍ؛ دقة ≥ ٨٥٪ بأولوية الاستدعاء):
الكاميرا ← **المرحلة ١: مرشّح شذوذ الحركة** (هبوط سرعة مفاجئ / تداخل صناديق / سكون ممتد) ← **المرحلة ٢: مصنّف CNN على المقاطع المرشَّحة فقط** (يقلّص الحوسبة والإنذار الكاذب معًا) ← **عتبة داخلية منخفضة عمدًا** (إعداد مستقل، وعتبة طبية أعلى منفصلة) ← **تنبيه مقتحم لكل الأدوار في نطاق الكاميرا: صوت، لا يُغلق إلا بإقرار صريح، يتجاوز الطابور المرتَّب كليًا**
بالتوازي: مقطع من المخزن الدائري (١٠ قبل + ١٠ بعد، مضغوط، رابط يفتح فورًا) + تمريرة ALPR على المركبات المتورطة (**فشلها لا يُلغي الحادث أبدًا**)

**بروتوكول الاستجابة الطارئة** (تصعيد تسلسلي — لا بثّ):
اختيار **أقرب جهة متاحة واحدة** (مجرّدة — كون الجهة شرطة أو مستشفى بيانات لا كود) ← **سجل المحوّلات**: `entity.channel_type` ← المحوّل (**بلا if/switch في منطق الأعمال**) ← `NotificationChannel.send()` ← **إيصال تسليم موحّد** ← مؤقّت ٦٠–٩٠ ثانية ← حالة الإقرار:
- **«في الطريق»** ← يُغلق التصعيد، **والتنبيه يبقى ظاهرًا موسومًا بـ«الجهة (س) في الطريق»**
- **«مشغول — كل الوحدات في مهام»** ← اعتذار موثّق، تخطّي المهلة، الجهة التالية فورًا
- **انتهاء المهلة** ← **واقعة محايدة تُسجَّل**، الجهة التالية + إشعار إحالة للسابقة

**سجل الأدلة المحايد:** أُرسل — سُلّم — أُقرّ — أُحيل (بالأوقات) + إيصال على مستوى النقل (يميّز «لم يصل» عن «وصل ولم يُقرّ») — **متاح للمجلس الطبي أو القضاء عند الطلب**

**سجل التدقيق (إلحاقي فقط):** كل خطوة أمنية تُغذّيه — الثقة + العتبة السارية + المسار المسلوك، **ملتقطة لحظة القرار**. ويشمل: من فتح المقطع، قرارات العتبات، المطابقات، الاشتباهات، درجات الخطورة، قراءات اللجنة، التنبيهات، الإقرارات، والمزامنة.

---

# ٣. مصفوفة الصلاحيات (RBAC)

| الإجراء | شرطي المرور | ضابط الأمن | المدير | المدير الأعلى |
|---|---|---|---|---|
| عرض المخالفات في نطاقه الجغرافي | ✅ | ❌ ¹ | ✅ (كل نطاقات إقليمه) | ✅ |
| عرض تقارير/إحصاءات على مستوى الإقليم | ❌ | ❌ | ✅ (إقليمه) | ✅ |
| عرض القائمة السوداء | ❌ (صراحةً) | ✅ | ✅ (قراءة فقط، إشراف) | ✅ |
| الإضافة للقائمة السوداء | ❌ (صراحةً) | ✅ | ❌ ¹ | ✅ |
| استقبال تنبيهات القائمة السوداء (والاشتباهات) | ❌ | ✅ | ❌ ¹ | ✅ |
| عرض التتبّع الحي | ❌ | ✅ | ❌ ¹ | ✅ |
| عرض إعدادات أوزان الخطورة | ❌ | ❌ | ✅ | ✅ |
| تعديل أوزان الخطورة (إصدار جديد) | ❌ | ❌ | ✅ | ✅ |
| تعديل عتبات الثقة (لوحة / حادث-داخلي / حادث-طبي) | ❌ | ❌ | ❌ ¹ | ✅ |
| إدارة المستخدمين (إنشاء/تعطيل/إسناد نطاق) | ❌ | ❌ | ❌ | ✅ |
| الوصول لسجل التدقيق | ❌ | ❌ | ❌ | ✅ |
| **استقبال تنبيهات الحوادث (نطاق كاميرته)** ² | ✅ | ✅ | ✅ | ✅ |
| **إقرار تنبيهات الحوادث (مسجَّل)** | ✅ | ✅ | ✅ | ✅ |
| **فتح رابط مقطع الحادث** (بلا بوابة موافقة؛ الفتح مسجَّل) | ✅ | ✅ | ✅ | ✅ |
| إضافة/إدارة جهات الاستجابة (عملية بيانات بحتة) | ❌ | ❌ | ❌ | ✅ |
| العمل ضمن لجنة مراجعة القراءات (في طبقته) | ✅ | ✅ | ✅ (بما فيها المُصعَّدة) | ✅ (الطبقة النهائية) |
| ترشيح/بحث الكشوفات بنوع المركبة (لون اللوحة) ضمن نطاق رؤيته | ✅ | ✅ | ✅ | ✅ |

**¹** مبدأ أقل امتياز: ما لم يُمنَح صراحةً في وصف الدور فهو ممنوع افتراضيًا؛ قابل للضبط حسب سياسة النشر من المدير الأعلى دون تغيير نموذج الطبقات الأربع.

**²** استثناء مقصود من حصر الأدوار: تنبيهات الحوادث تصل لكل من في نطاق الكاميرا **بصرف النظر عن الدور**، لأنها شأن سلامة عامة. وكل إجراء أعلاه يُكتب في سجل التدقيق.

---

# ٤. سجل القرارات المعمارية

## ١. المصادقة والصلاحيات
- **AD-1.1** — أربعة أدوار ثابتة (شرطي مرور، ضابط أمن، مدير، مدير أعلى) بـ RBAC + JWT. الطبقات الثابتة تطابق التسلسل التنظيمي الحقيقي وتُبقي سلّم تصعيد اللجنة واضح المعالم.
- **AD-1.2** — شرطي المرور يرى مخالفات نطاقه الجغرافي فقط، ولا وصول له للقائمة السوداء. حصر الاختصاص يفرض مبدأ «الحاجة للمعرفة».
- **AD-1.3** — ضابط الأمن يملك الكتابة في القائمة السوداء وتنبيهاتها والتتبّع الحي. التعامل مع المركبات المطلوبة وظيفة أمنية، وفصل صلاحية الكتابة يُنشئ مساءلة.
- **AD-1.4** — المدير يشرف على إقليم كامل ويعدّل أوزان الخطورة (بإصدارات). تغيير الأوزان قرار سياسات، فمكانه الإدارة الإقليمية.
- **AD-1.5** — المدير الأعلى يملك إدارة المستخدمين وسجل التدقيق وإعدادات العتبات وإدارة جهات الاستجابة. تركيز صلاحية الإعداد يُبقي كل تغيير سياسة منسوبًا لشخص.
- **AD-1.6** — سجل تدقيق إلحاقي إلزامي لكل استعلام أمني. شرط أخلاقي معلن: **لا استخدام للنظام بلا أثر قابل للمراجعة**.
- **AD-1.7** — تنبيهات الحوادث مستثناة من حصر الأدوار: تصل لكل من في نطاق الكاميرا. السلامة العامة تعلو حدود الأدوار، والإقرارات تبقى مسجَّلة.

## ٢. قاعدة البيانات ومطابقة القائمة السوداء
- **AD-2.1** — مفتاح المطابقة **مركّب** (المحافظة + الرقم)، ولا يُطابَق الرقم وحده أبدًا، ويُفرض بفهرس فريد مشترك. نفس رقم اللوحة موجود فعلًا في محافظات مختلفة، والمطابقة بالرقم وحده **تُوقِف بريئًا**.
- **AD-2.2** — `governorate_code` **مقيَّد بمداه الصحيح ١..٢٢** (خانة أو خانتان)، و`plate_number` مداه ١–٦ خانات؛ وهما **حقلان مصدران موسومان منفصلان**، **ولا يُستخدم التمييز بعدد الخانات بينهما في أي مكان**. فقد يتطابق عدد خاناتهما (محافظة ١٢ مقابل رقم لوحة من خانتين)، فالطول لا يصلح أبدًا للتفريق — **لكن قيد التحقق في قاعدة البيانات على `governorate_code` يجب أن يكون `1..22` لا مجرد «١–٦ خانات»، وإلا قبِل المخطط قيم محافظات مستحيلة بصمت**.
- **AD-2.3** — المطابقة تلقائية بالكامل بهدف أقل من ٥٠ms (فهرس مركّب + كاش Redis)؛ الضابط **يستقبل النتيجة ولا يبحث يدويًا**. البحث اليدوي يضيف تأخيرًا ويقوّض ضمانة التدقيق.
- **AD-2.4** — القراءات الجزئية **لا تُهمَل ولا تُعامَل كتطابق مؤكّد**: تُحوَّل فورًا لاستشارة PaddleX، وإن لم تُحسم تُعرض كـ«⚠ اشتباه يحتاج تأكيدًا بصريًا» مع الصورة، **بوسم بصري مختلف** عن التطابق المؤكّد. الإهمال يفقد إصابات حقيقية، والتأكيد القاطع يُنشئ اتهامًا باطلًا.
- **AD-2.5** — نوع المركبة يُشتق **من لون اللوحة فقط**، ويُخزَّن كحقل ويُتاح كمرشّح بحث. تصنيف اللون أمتن من قراءة النص ويُرمّز الفئة قانونيًا.
- **AD-2.6** — كل قرار آلي يسجّل **لحظة اتخاذه**: قيمة الثقة، العتبة السارية، والمسار المسلوك. هذه حقائق **لا يمكن إعادة بنائها لاحقًا**.
- **AD-2.7** — إعدادات العتبات مُصدَّرة لكل وحدة وقابلة للضبط باستقلال. الوحدات لها ملامح كلفة خطأ متعاكسة.

## ٣. قراءة اللوحة والتصعيد الواعي بالثقة
- **AD-3.1** — كاشف YOLOv8n منتهٍ ومجمَّد (mAP50 = 99.4%)، ولا يُعاد تصميمه.
- **AD-3.2** — CRNN مخصّص بجذع CNN مشترك **ورأسين مستقلَّين تمامًا** (عربي، إنجليزي) بخسارة CTC، وبترتيب بناء صارم: **الرأس الإنجليزي أولًا** (خط الأساس الحالي **٢١.٢٪** تطابق كامل على ١٠١١ لوحة، بعد ضبط الإصدار الثاني) ← الرأس العربي ← التحقق المتبادل **مع ترجيح الإنجليزي عند الاختلاف**. الرأسان المستقلان يُنتجان قراءتين غير مترابطتين فعلًا، وهو ما يجعل التحقق المتبادل حقيقيًا.
- **AD-3.3** — PaddleOCR/PaddleX **نُزِّل لطبقة استشارة ثانوية** في بيئة Python 3.12 معزولة. بايثون 3.13 منع بناء onnx/tokenizers، والعزل يُحيي قيمته دون تلويث البيئة الأساسية.
- **AD-3.4** — **يُستشار PaddleX فقط عند وقوع ثقة CRNN في المنطقة الرمادية، لا على كل لوحة.** مبدأ التصعيد التدريجي مطبَّقًا على النماذج.
- **AD-3.5** — القراءات الغامضة تذهب للجنة من **ثلاثة موظفين بالضبط من نفس الطبقة** — لا بثّ جماعي. البثّ يُعيد إنتاج مشكلة «التنبيه المتجاهَل» عبر تشتّت المسؤولية.
- **AD-3.6** — إجابات المراجعين **مخفيّة حتى يُرسل كلٌّ قراءته مستقلًّا**. الإجابات الظاهرة تُرسي تحيّزًا لدى اللاحقين — نفس مبدأ «الاستقلال ثم المقارنة» في رأسي CRNN.
- **AD-3.7** — اتفاق ٢ من ٣ يعتمد ويغلق فورًا؛ اختلاف الثلاثة يُصعَّد للطبقة الأعلى.
- **AD-3.8** — كل قراءة بشرية تُخزَّن مع صورتها وتُصدَّر دوريًا كبيانات إعادة تدريب. «نظام يتغذّى على أخطائه».

## ٤. خطورة المخالفات
- **AD-4.1** — الخطورة **درجة مستمرة لا ثنائية**، والمخالفات تُعرض مرتَّبة بها. التنبيهات الثنائية ستولّد آلافًا يوميًا يتجاهلها الشرطي خلال أسبوع.
- **AD-4.2** — عوامل التسجيل تصف **السياق لا المركبة**: الازدحام (يُقاس تلقائيًا)، الأثر على الحركة (DeepSORT: هل توقّفت مركبات أو انحرفت)، الموقع الحسّاس (لكل كاميرا)، والوقت مقترنًا بالموقع. **السياق هو ما يحدّد الخطر الفعلي**.
- **AD-4.3** — الأوزان: قيم أوليّة ثابتة مع تحديثات دورية **بمراجعة بشرية**؛ والتعلّم التلقائي من سلوك الشرطي **مرفوض عمدًا**. التعلّم التلقائي يُؤسِّس تحيّز الشرطي.
- **AD-4.4** — كل مخالفة تخزّن **إصدار الأوزان بالضبط** الذي حُسبت تحته. وإلا قُورنت مخالفات بينها أشهر تحت معايير مختلفة بصمت.
- **AD-4.5** — المعادلة والأوزان قابلة للتعديل من لوحة الإدارة وقابلة للتوسّع بعوامل مستقبلية. ضبط السياسات يجب ألا يستلزم إعادة نشر.

## ٥. كشف الحوادث
- **AD-5.1** — الحوادث **منفصلة تمامًا** عن المخالفات، لها مسار تنبيه خاص، **ولا تدخل الطابور المرتَّب أبدًا**. بُعد «الساعة الذهبية» الإنساني يجب أن يقاطع لا أن ينتظر في طابور.
- **AD-5.2** — تنبيه مقتحم: مقاطعة ملء الشاشة، صوت، لا يُغلق إلا بإقرار صريح؛ **زمن مستهدف ≤ ٥ ثوانٍ** من الوقوع. *(مطابق للمقترح المُسلَّم — صُحِّح عن مسوّدة داخلية سابقة شدّدته خطأً إلى ٣ ثوانٍ)*
- **AD-5.3** — التصعيد **معكوس** عن اللوحات والمخالفات: الشك ← أرسل فورًا وتحقّق بعد. **العتبة منخفضة/حسّاسة عمدًا — قرار مقصود وموثّق**. الإنذار الكاذب يكلّف دقيقة، والحادث الفائت يكلّف أرواحًا.
- **AD-5.4** — كشف هجين من مرحلتين: مرشّح شذوذ حركة سريع ← مصنّف فيديو CNN على المقاطع المُعلَّمة فقط. يقلّص كلفة الحوسبة ومعدل الإنذار الكاذب معًا.
- **AD-5.5** — حزمة التنبيه تشمل المقطع والموقع والطابع الزمني واللوحات المتورطة عبر ALPR عند الطلب — **وفشل قراءة اللوحة لا يُلغي الحادث أبدًا**.
- **AD-5.6** — تنبيهات الحوادث تصل **لكل من في نطاق الكاميرا بصرف النظر عن الدور**؛ والإقرارات مسجَّلة في التدقيق.
- **AD-5.7** — المصنّف مدرَّب على مجموعات بيانات أجنبية/عامة (لا بيانات حوادث يمنية موسومة) — **فجوة مجال موثّقة**؛ عتبته قابلة للضبط باستقلال، ويُتوقَّع إعادة معايرتها بعد النشر.
- **AD-5.8** — دقة تصنيف الحوادث المستهدفة **≥ ٨٥٪**، **أدنى عمدًا** من هدف قراءة اللوحة (≥ ٩٥٪). *(مطابق للمقترح المُسلَّم — صُحِّح عن مسوّدة داخلية سابقة رفعته خطأً إلى ٩٠٪)* يُقدِّم الاستدعاء على الدقة.

## ٦. بروتوكول الاستجابة الطارئة
- **AD-6.1** — كيان `ResponderEntity` **مجرّد**: لا تمييز بنيوي بين شرطة/مستشفى/مركز صحي — `entity_type` **حقل بيانات**، ومنطق الأعمال لا يتفرّع عليه أبدًا. إضافة مستشفى لاحقًا = **صفّ واحد، لا تعديل كود**.
- **AD-6.2** — التصعيد **تسلسلي** لأقرب جهة واحدة بمؤقّت ٦٠–٩٠ ثانية؛ وعند انتهائه ينتقل للتالية **ويُشعِر السابقة بالإحالة**. البثّ الجماعي يسبّب تشتّت المسؤولية.
- **AD-6.3** — ثلاث حالات إقرار: **«في الطريق»** (يُغلق التصعيد ويبقى التنبيه ظاهرًا موسومًا)، **«مشغول»** (اعتذار موثّق وتقدُّم فوري)، **انتهاء المهلة** (واقعة محايدة تُسجَّل ثم تقدُّم).
- **AD-6.4** — **النظام يوثّق ولا يحكم**: سجل أدلة محايد (أُرسل/سُلّم/أُقرّ/أُحيل + الأوقات) مع إيصال تسليم على مستوى النقل؛ **قابل للتقديم للمجلس الطبي أو القضاء**.
- **AD-6.5** — مخزن دائري ٣٠ ثانية لكل كاميرا؛ ومقطع الحادث = **١٠ ثوانٍ قبل + ١٠ بعد**. *(تقسيم نهائي — يَنسخ مسوّدة سابقة ١٥+٥)*
- **AD-6.6** — المقطع **منخفض الجودة/مضغوط عمدًا**، يُقدَّم كرابط يفتح فورًا؛ والأصل عالي الجودة يبقى محليًا. أداة قرار لا أرشيف، **وضعف الإنترنت في اليمن يجعل الضغط شرطًا لازمًا**.
- **AD-6.7** — **لا بوابة موافقة على فتح المقطع**؛ وكل فتح مسجَّل في التدقيق؛ وحذف تلقائي بعد إغلاق الحالة أو انتهاء مدة الاحتفاظ.
- **AD-6.8** — **حقلا عتبة مستقلان**: الداخلي (شرطة) أدنى، والطبي أعلى. الإنذار الداخلي الكاذب يكلّف دقيقة، والطبي الكاذب **يُخرج سيارة إسعاف بلا داعٍ**.
- **AD-6.9** — **جاهزية لا اتصال**: مسار الإرسال الخارجي منفَّذ بالكامل من الطرف إلى الطرف مقابل مُرسِل تجريبي (MockChannel)؛ الغائب هو **الطرف المستقبِل الحقيقي فقط**. ونقطة `POST /api/v1/incident-alert` موثّقة بمخطط حمولة ومفتاح مصادقة لكل جهة. **معيار القبول: التكامل = «إدخال بيانات + تسليم مفتاح API»، وصفر أسطر كود معدَّلة**.

## ٧. قابلية التوسّع — نمط المحوّلات
- **AD-7.1** — واجهة مجرّدة واحدة: `NotificationChannel.send(entity, alert_payload) -> DeliveryReceipt`؛ والنواة تستدعي `send()` فقط **ولا تعلم أبدًا** القناة ولا هوية المستقبِل.
- **AD-7.2** — محوّلات مستقلّة: `InternalDashboardChannel` (WebSocket — **الوحيد المُفعَّل الآن**)، `WebPortalChannel`، `SmsChannel`، `RestApiChannel`، `MockChannel`.
- **AD-7.3** — اختيار المحوّل **مدفوع بالبيانات** عبر سجل مفتاحه `channel_type`؛ **وممنوع منعًا باتًا** أي if/switch على نوع الجهة أو القناة في منطق الأعمال.
- **AD-7.4** — كل محوّل يرجع **نفس بنية `DeliveryReceipt`**. النتائج الموحّدة تجعل منطق التصعيد يعمل بالشكل ذاته عبر كل قناة.
- **AD-7.5** — صفّ الجهة يحمل كل ما يلزم للتوصيل (`channel_type` + `channel_config` مرن)؛ ولا كود جديد إلا لنوع قناة **جديد فعلًا**، وحينها **المحوّل وحده**. المعيار النهائي: مستشفى بـSMS + آخر بـAPI + ثالث ببوابة ويب، **كلهم بإدخال بيانات وصفر تغييرات منطقية**.

## ٨. العمل دون اتصال والنشر
- **AD-8.1** — **offline-first إلزامي**: طابور طرفي محلي لكل موقع كاميرا، ومزامنة تلقائية عند عودة الاتصال. الكهرباء والإنترنت في اليمن غير مستقرّين.
- **AD-8.2** — **صفر اعتماد** على خدمات خارجية/سحابية؛ **صفر بيانات تغادر** البنية المحلية؛ والعمل بالكامل داخل الشبكة الوطنية («السيادة الرقمية»).
- **AD-8.3** — المكدّس الثابت: FastAPI، PostgreSQL، Redis، WebSocket، React.js، JWT + HTTPS/SSL، Docker.
- **AD-8.4** — إصدارات النماذج **كيانات من الدرجة الأولى**؛ وكل كشف/قراءة/حادث يشير لإصدار النموذج الذي أنتجه؛ وتصحيحات اللجنة تُغذّي إعادة التدريب الدورية.
