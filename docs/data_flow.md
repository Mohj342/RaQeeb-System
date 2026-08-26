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
