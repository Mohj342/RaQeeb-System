-- ============================================================
--  RaQeeb System – قاعدة بيانات نظام رقيب
--  نظام ذكي للمراقبة المرورية والأمنية
--  جامعة ذمار – كلية الحاسبات والمعلوماتية
--  الإصدار: 1.0.0 | السنة الدراسية: 2025-2026
-- ============================================================

-- ────────────────────────────────────────────────────────────
-- 0. إعداد قاعدة البيانات
-- ────────────────────────────────────────────────────────────

CREATE DATABASE raqeeb_db
    WITH ENCODING 'UTF8'
    LC_COLLATE = 'ar_YE.UTF-8'
    LC_CTYPE   = 'ar_YE.UTF-8'
    TEMPLATE   = template0;

-- تفعيل امتداد UUID (اختياري للمستقبل)
-- CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- ────────────────────────────────────────────────────────────
-- 1. جدول المستخدمين  (users)
--    يحتوي على جميع مستخدمي النظام بصلاحياتهم المختلفة
-- ────────────────────────────────────────────────────────────

CREATE TYPE user_role AS ENUM (
    'traffic',      -- مروري: يشوف المخالفات المرورية فقط
    'security',     -- أمني: يشوف الأمن + المرور
    'admin',        -- إداري: كل الصلاحيات + إدارة المستخدمين
    'superadmin'    -- سوبر أدمن: إعدادات النظام الكاملة
);

CREATE TABLE users (
    user_id         SERIAL          PRIMARY KEY,
    username        VARCHAR(50)     NOT NULL UNIQUE,
    password_hash   VARCHAR(255)    NOT NULL,
    full_name       VARCHAR(100)    NOT NULL,
    role            user_role       NOT NULL DEFAULT 'traffic',
    is_active       BOOLEAN         NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    last_login      TIMESTAMP,

    CONSTRAINT chk_username_length CHECK (LENGTH(username) >= 4)
);

COMMENT ON TABLE  users               IS 'جميع مستخدمي النظام';
COMMENT ON COLUMN users.password_hash IS 'مشفر بـ bcrypt — لا يُخزن النص الصريح أبداً';
COMMENT ON COLUMN users.role          IS 'traffic | security | admin | superadmin';

-- ────────────────────────────────────────────────────────────
-- 2. جدول الكاميرات  (cameras)
--    يحتوي على جميع الكاميرات المسجلة في الشبكة
-- ────────────────────────────────────────────────────────────

CREATE TYPE camera_type   AS ENUM ('fixed', 'mobile');
CREATE TYPE camera_status AS ENUM ('online', 'offline', 'maintenance');

CREATE TABLE cameras (
    camera_id       SERIAL          PRIMARY KEY,
    name            VARCHAR(100)    NOT NULL UNIQUE,
    location_name   VARCHAR(200)    NOT NULL,
    latitude        DECIMAL(10,7),
    longitude       DECIMAL(10,7),
    stream_url      VARCHAR(500)    NOT NULL,
    type            camera_type     NOT NULL DEFAULT 'fixed',
    status          camera_status   NOT NULL DEFAULT 'offline',
    last_heartbeat  TIMESTAMP,
    added_by        INT             REFERENCES users(user_id) ON DELETE SET NULL,
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE  cameras            IS 'جميع الكاميرات المسجلة في الشبكة';
COMMENT ON COLUMN cameras.stream_url IS 'رابط البث: http://IP:8080/shot.jpg أو RTSP';
COMMENT ON COLUMN cameras.type       IS 'fixed=ثابتة | mobile=متنقلة مع دورية';

-- ────────────────────────────────────────────────────────────
-- 3. جدول سجل المركبات  (vehicles_log)
--    يُسجَّل كل مركبة رصدتها أي كاميرا
-- ────────────────────────────────────────────────────────────

CREATE TYPE vehicle_type AS ENUM (
    'car', 'motorcycle', 'bus', 'truck', 'unknown'
);

CREATE TABLE vehicles_log (
    log_id          BIGSERIAL       PRIMARY KEY,
    camera_id       INT             NOT NULL REFERENCES cameras(camera_id) ON DELETE CASCADE,
    plate_text      VARCHAR(30),            -- NULL إذا لم تُقرأ اللوحة
    vehicle_type    vehicle_type    NOT NULL DEFAULT 'unknown',
    vehicle_color   VARCHAR(30),
    confidence      DECIMAL(5,2),           -- نسبة ثقة OCR (0–100)
    image_path      VARCHAR(500),           -- مسار الصورة الملتقطة
    detected_at     TIMESTAMP       NOT NULL DEFAULT NOW(),
    synced          BOOLEAN         NOT NULL DEFAULT TRUE  -- FALSE إذا جاءت من وضع Offline
);

COMMENT ON TABLE  vehicles_log             IS 'كل مركبة رصدتها أي كاميرا في الشبكة';
COMMENT ON COLUMN vehicles_log.confidence  IS 'نسبة ثقة OCR: 0 (لا شيء) إلى 100 (مثالي)';
COMMENT ON COLUMN vehicles_log.synced      IS 'FALSE تعني البيانات جاءت من وضع عدم الاتصال';

-- ────────────────────────────────────────────────────────────
-- 4. جدول المخالفات المرورية  (violations)
--    كل مخالفة مرورية مكتشفة مرتبطة بسجل مركبة
-- ────────────────────────────────────────────────────────────

CREATE TYPE violation_type AS ENUM (
    'speeding',         -- تجاوز السرعة
    'wrong_direction',  -- السير عكس الاتجاه
    'red_light',        -- تجاوز إشارة حمراء
    'illegal_parking',  -- وقوف خاطئ
    'no_plate',         -- بدون لوحة
    'stop_line'         -- تجاوز خط التوقف
);

CREATE TYPE violation_severity AS ENUM ('low', 'medium', 'high');
CREATE TYPE violation_status   AS ENUM ('new', 'reviewed', 'issued', 'dismissed');

CREATE TABLE violations (
    violation_id    BIGSERIAL           PRIMARY KEY,
    log_id          BIGINT              NOT NULL REFERENCES vehicles_log(log_id) ON DELETE CASCADE,
    camera_id       INT                 NOT NULL REFERENCES cameras(camera_id) ON DELETE CASCADE,
    violation_type  violation_type      NOT NULL,
    severity        violation_severity  NOT NULL DEFAULT 'medium',
    speed_kmh       DECIMAL(5,1),               -- تُملأ فقط إذا كانت مخالفة سرعة
    image_path      VARCHAR(500),
    status          violation_status    NOT NULL DEFAULT 'new',
    detected_at     TIMESTAMP           NOT NULL DEFAULT NOW()
);

COMMENT ON TABLE  violations           IS 'جميع المخالفات المرورية المرصودة';
COMMENT ON COLUMN violations.speed_kmh IS 'السرعة المقدَّرة — تُملأ فقط لمخالفات السرعة';

-- ────────────────────────────────────────────────────────────
-- 5. جدول القائمة السوداء  (blacklist)
--    اللوحات المطلوبة أمنياً أو المسروقة
-- ────────────────────────────────────────────────────────────

CREATE TYPE threat_level AS ENUM ('low', 'medium', 'high', 'critical');

CREATE TABLE blacklist (
    blacklist_id    SERIAL          PRIMARY KEY,
    plate_text      VARCHAR(30)     NOT NULL UNIQUE,
    reason          TEXT            NOT NULL,
    threat_level    threat_level    NOT NULL DEFAULT 'medium',
    added_by        INT             REFERENCES users(user_id) ON DELETE SET NULL,
    added_at        TIMESTAMP       NOT NULL DEFAULT NOW(),
    expires_at      TIMESTAMP,              -- NULL = لا تنتهي
    is_active       BOOLEAN         NOT NULL DEFAULT TRUE
);

COMMENT ON TABLE  blacklist             IS 'اللوحات المطلوبة أمنياً — يديرها الأمن فقط';
COMMENT ON COLUMN blacklist.expires_at  IS 'NULL تعني نشطة إلى أجل غير مسمى';
COMMENT ON COLUMN blacklist.added_by    IS 'يجب أن يكون المستخدم بدور security أو أعلى';

-- ────────────────────────────────────────────────────────────
-- 6. جدول الإنذارات  (alerts)
--    كل إنذار ناتج عن تطابق مع القائمة السوداء أو مخالفة حرجة
-- ────────────────────────────────────────────────────────────

CREATE TYPE alert_type   AS ENUM ('blacklist_match', 'duplicate_plate', 'forged_plate', 'critical_violation');
CREATE TYPE alert_priority AS ENUM ('low', 'medium', 'high', 'critical');
CREATE TYPE alert_status   AS ENUM ('new', 'acknowledged', 'resolved', 'false_alarm');

CREATE TABLE alerts (
    alert_id        BIGSERIAL       PRIMARY KEY,
    log_id          BIGINT          NOT NULL REFERENCES vehicles_log(log_id) ON DELETE CASCADE,
    blacklist_id    INT             REFERENCES blacklist(blacklist_id) ON DELETE SET NULL,
    violation_id    BIGINT          REFERENCES violations(violation_id) ON DELETE SET NULL,
    alert_type      alert_type      NOT NULL,
    priority        alert_priority  NOT NULL DEFAULT 'high',
    image_path      VARCHAR(500),
    status          alert_status    NOT NULL DEFAULT 'new',
    created_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    resolved_by     INT             REFERENCES users(user_id) ON DELETE SET NULL,
    resolved_at     TIMESTAMP
);

COMMENT ON TABLE alerts IS 'كل الإنذارات الصادرة عن النظام — أمنية ومرورية';

-- ────────────────────────────────────────────────────────────
-- 7. جدول مسارات المركبات  (vehicle_tracks)
--    يتتبع مسار أي مركبة عبر الكاميرات المختلفة
-- ────────────────────────────────────────────────────────────

CREATE TABLE vehicle_tracks (
    track_id        BIGSERIAL       PRIMARY KEY,
    plate_text      VARCHAR(30)     NOT NULL,
    camera_id       INT             NOT NULL REFERENCES cameras(camera_id) ON DELETE CASCADE,
    log_id          BIGINT          NOT NULL REFERENCES vehicles_log(log_id) ON DELETE CASCADE,
    tracked_at      TIMESTAMP       NOT NULL DEFAULT NOW(),
    latitude        DECIMAL(10,7),
    longitude       DECIMAL(10,7)
);

COMMENT ON TABLE vehicle_tracks IS 'مسار كل مركبة عبر الكاميرات — يُرسم على الخريطة التفاعلية';

-- ────────────────────────────────────────────────────────────
-- 8. جدول سجل التدقيق  (audit_log)
--    يسجل كل عملية حساسة تتم في النظام
-- ────────────────────────────────────────────────────────────

CREATE TABLE audit_log (
    audit_id        BIGSERIAL       PRIMARY KEY,
    user_id         INT             REFERENCES users(user_id) ON DELETE SET NULL,
    action          VARCHAR(100)    NOT NULL,   -- مثال: 'ADD_BLACKLIST', 'DELETE_USER'
    table_name      VARCHAR(50),
    record_id       BIGINT,
    old_value       JSONB,
    new_value       JSONB,
    performed_at    TIMESTAMP       NOT NULL DEFAULT NOW(),
    ip_address      INET
);

COMMENT ON TABLE audit_log IS 'سجل تدقيق شامل لكل العمليات الحساسة — لا يُحذف أبداً';

-- ────────────────────────────────────────────────────────────
-- 9. الفهارس (Indexes) لتسريع الاستعلامات
-- ────────────────────────────────────────────────────────────

-- vehicles_log: البحث برقم اللوحة والوقت أكثر العمليات تكراراً
CREATE INDEX idx_vlog_plate       ON vehicles_log(plate_text);
CREATE INDEX idx_vlog_detected    ON vehicles_log(detected_at DESC);
CREATE INDEX idx_vlog_camera      ON vehicles_log(camera_id);

-- violations: البحث حسب النوع والوقت
CREATE INDEX idx_viol_type        ON violations(violation_type);
CREATE INDEX idx_viol_detected    ON violations(detected_at DESC);
CREATE INDEX idx_viol_status      ON violations(status);

-- blacklist: البحث برقم اللوحة الأكثر استخداماً
CREATE INDEX idx_black_plate      ON blacklist(plate_text);
CREATE INDEX idx_black_active     ON blacklist(is_active);

-- alerts: الإنذارات الجديدة يجب أن تظهر أولاً
CREATE INDEX idx_alerts_status    ON alerts(status);
CREATE INDEX idx_alerts_created   ON alerts(created_at DESC);
CREATE INDEX idx_alerts_priority  ON alerts(priority);

-- vehicle_tracks: تتبع لوحة معينة
CREATE INDEX idx_tracks_plate     ON vehicle_tracks(plate_text);
CREATE INDEX idx_tracks_time      ON vehicle_tracks(tracked_at DESC);

-- cameras: البحث عن كاميرات نشطة
CREATE INDEX idx_cameras_status   ON cameras(status);

-- audit_log: البحث حسب المستخدم والوقت
CREATE INDEX idx_audit_user       ON audit_log(user_id);
CREATE INDEX idx_audit_time       ON audit_log(performed_at DESC);

-- ────────────────────────────────────────────────────────────
-- 10. بيانات أولية للاختبار (Seed Data)
-- ────────────────────────────────────────────────────────────

-- مستخدم سوبر أدمن افتراضي
-- كلمة المرور: Admin@1234 (مشفرة بـ bcrypt rounds=12)
INSERT INTO users (username, password_hash, full_name, role) VALUES
    ('superadmin', '$2b$12$examplehashhere', 'مشرف النظام', 'superadmin'),
    ('admin1',     '$2b$12$examplehashhere', 'المشرف الأول', 'admin'),
    ('security1',  '$2b$12$examplehashhere', 'ضابط أمن',   'security'),
    ('traffic1',   '$2b$12$examplehashhere', 'ضابط مرور',  'traffic');

-- كاميرات تجريبية
INSERT INTO cameras (name, location_name, latitude, longitude, stream_url, type, added_by) VALUES
    ('CAM-001', 'تقاطع دوار الصمود – ذمار',   14.5478, 44.4041, 'http://192.168.1.101:8080/shot.jpg', 'fixed',  2),
    ('CAM-002', 'مدخل مدينة ذمار الشمالي',    14.5612, 44.3987, 'http://192.168.1.102:8080/shot.jpg', 'fixed',  2),
    ('CAM-003', 'دورية أمن متنقلة #1',         14.5490, 44.4010, 'http://192.168.1.103:8080/shot.jpg', 'mobile', 3);

-- لوحات في القائمة السوداء (تجريبية)
INSERT INTO blacklist (plate_text, reason, threat_level, added_by) VALUES
    ('أ ب ت 1234',  'مركبة مسروقة – بلاغ رقم 2024/501', 'high',     3),
    ('ي و ن 5678',  'مطلوب أمنياً – قضية جنائية',        'critical', 3),
    ('م ح م 9999',  'مركبة بلوحة منتهية الصلاحية',       'low',      3);

-- ────────────────────────────────────────────────────────────
-- 11. Views مفيدة للاستعلامات المتكررة
-- ────────────────────────────────────────────────────────────

-- آخر 100 مركبة مرصودة مع اسم الكاميرا
CREATE OR REPLACE VIEW v_recent_detections AS
SELECT
    vl.log_id,
    vl.plate_text,
    vl.vehicle_type,
    vl.confidence,
    vl.detected_at,
    c.name        AS camera_name,
    c.location_name,
    c.latitude,
    c.longitude
FROM vehicles_log vl
JOIN cameras c ON vl.camera_id = c.camera_id
ORDER BY vl.detected_at DESC
LIMIT 100;

-- الإنذارات النشطة غير المعالجة
CREATE OR REPLACE VIEW v_active_alerts AS
SELECT
    a.alert_id,
    a.alert_type,
    a.priority,
    a.created_at,
    vl.plate_text,
    vl.image_path,
    c.name        AS camera_name,
    c.location_name,
    b.reason      AS blacklist_reason,
    b.threat_level
FROM alerts a
JOIN vehicles_log vl ON a.log_id = vl.log_id
JOIN cameras c       ON vl.camera_id = c.camera_id
LEFT JOIN blacklist b ON a.blacklist_id = b.blacklist_id
WHERE a.status = 'new'
ORDER BY
    CASE a.priority
        WHEN 'critical' THEN 1
        WHEN 'high'     THEN 2
        WHEN 'medium'   THEN 3
        ELSE 4
    END,
    a.created_at DESC;

-- إحصاءات يومية للمخالفات
CREATE OR REPLACE VIEW v_daily_violations AS
SELECT
    DATE(detected_at)  AS day,
    violation_type,
    severity,
    COUNT(*)           AS total
FROM violations
GROUP BY DATE(detected_at), violation_type, severity
ORDER BY day DESC;

-- ────────────────────────────────────────────────────────────
-- 12. دالة التحقق من اللوحات المكررة
--     تُستدعى تلقائياً عند إدخال كل سجل جديد
-- ────────────────────────────────────────────────────────────

CREATE OR REPLACE FUNCTION check_duplicate_plate()
RETURNS TRIGGER AS $$
DECLARE
    duplicate_count INT;
    time_window     INTERVAL := INTERVAL '2 minutes';
BEGIN
    -- هل ظهرت نفس اللوحة في كاميرا مختلفة خلال آخر دقيقتين؟
    SELECT COUNT(*) INTO duplicate_count
    FROM vehicles_log
    WHERE plate_text  = NEW.plate_text
      AND camera_id  != NEW.camera_id
      AND detected_at > NOW() - time_window
      AND log_id     != NEW.log_id;

    IF duplicate_count > 0 AND NEW.plate_text IS NOT NULL THEN
        INSERT INTO alerts (log_id, alert_type, priority)
        VALUES (NEW.log_id, 'duplicate_plate', 'critical');
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_duplicate_plate
    AFTER INSERT ON vehicles_log
    FOR EACH ROW
    EXECUTE FUNCTION check_duplicate_plate();

-- ────────────────────────────────────────────────────────────
-- 13. دالة الإنذار عند تطابق القائمة السوداء
-- ────────────────────────────────────────────────────────────

CREATE OR REPLACE FUNCTION check_blacklist_match()
RETURNS TRIGGER AS $$
DECLARE
    bl_record blacklist%ROWTYPE;
BEGIN
    SELECT * INTO bl_record
    FROM blacklist
    WHERE plate_text = NEW.plate_text
      AND is_active  = TRUE
    LIMIT 1;

    IF FOUND THEN
        INSERT INTO alerts (log_id, blacklist_id, alert_type, priority)
        VALUES (
            NEW.log_id,
            bl_record.blacklist_id,
            'blacklist_match',
            CASE bl_record.threat_level
                WHEN 'critical' THEN 'critical'::alert_priority
                WHEN 'high'     THEN 'high'::alert_priority
                WHEN 'medium'   THEN 'medium'::alert_priority
                ELSE 'low'::alert_priority
            END
        );
    END IF;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trg_blacklist_match
    AFTER INSERT ON vehicles_log
    FOR EACH ROW
    EXECUTE FUNCTION check_blacklist_match();

-- ────────────────────────────────────────────────────────────
-- انتهى السكريبت
-- RaQeeb Database Schema v1.0.0
-- ────────────────────────────────────────────────────────────
