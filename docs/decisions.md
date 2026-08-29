# قرارات التصميم — رقيب

قرارات معمارية/تصميمية (لا سرد تجارب — هذا بـ`docs/experiments.md`). كل قرار مع السبب والبديل المرفوض إن وجد.

> **يُحدَّث تلقائياً بعد كل قرار تصميمي جديد** بدون ما يُطلب صراحة.

---

## التخلي عن PaddleX/PaddleOCR fine-tuning كمسار أساسي لقراءة الأرقام

**القرار:** إيقاف مسار الفاين-تيون عبر PaddleX (`arabic_PP-OCRv5_mobile_rec`) كحل نهائي، والانتقال لموديل مخصص (انظر القرار التالي).

**السبب:**
1. **فشل تقني:** تثبيت إضافة التدريب (`paddlex --install PaddleOCR`) يتطلب بناء حزم من المصدر (onnx، tokenizers) على بايثون 3.13، وهذا يحتاج Visual Studio C++ Build Tools + Rust toolchain غير متوفرين — عائق تثبيت حقيقي (انظر أيضاً `experiments.md`، محاولة 2026-07-29).
2. **عدم تناسب المعمارية مع المهمة:** `arabic_PP-OCRv5_mobile_rec` مبني ليتعرف على قاموس ضخم (747 رمز يغطي عشرات اللغات/الرموز — عربي، لاتيني، رموز ترقيم، إلخ)، بينما مهمتنا الفعلية هي **10 أصناف فقط (الأرقام 0-9)**. هذا فرق حجم مهمة كبير — استخدام معمارية بهذا الحجم لمهمة أبسط بكثير مصدر تعقيد غير ضروري، ومناسب أكثر لموديل مبني خصيصاً.

**البديل المعتمد:** انظر القرار التالي (CRNN مخصص).

**ملاحظة:** بيانات وسكربتات التحضير (`ai_engine/prepare_ocr_finetune_data.py`, `finetune_ocr_config.yaml`) أُبقيت بالمستودع كمرجع تاريخي، غير مُستخدمة بالخط الحالي.

**تحديث موازٍ (2026-08-24+):** المستخدم طلب إصلاح مشكلة التثبيت (تثبيت VS Build Tools + Rust) **بالتوازي مع** CRNN، مو بدلاً عنه — الهدف امتلاك الخيارين لو احتجنا لاحقاً نقارن أو نستخدم قدرات PaddleOCR الأخرى (مثل الكشف det نفسه، اللي ما زلنا نستخدمه بغض النظر عن قرار الـfine-tuning).

**تصحيح/تحديث لاحق (2026-08-24، بعد فشل التثبيت النهائي على 3.13 — انظر `experiments.md`):** هذا القرار **لا يعني إلغاء PaddleX نهائياً** — انظر القسم الجديد أسفل "إعادة تفعيل PaddleX كمحرك قراءة موازٍ" لتفاصيل الدور المُعاد تعريفه له (استشارة عند الثقة المنخفضة، مو محرك أساسي ولا حتى خط أساس مقارنة فقط).

---

## إعادة تفعيل PaddleX كمحرك قراءة موازٍ ("أكثر من عين")، مو بديل عن CRNN

**تحديث/تصحيح على قرار "التخلي عن PaddleX" أعلاه** — القرار الأصلي كان تفسيره الضمني "PaddleX خارج الصورة كلياً". هذا غير دقيق: PaddleX **يرجع لدوره، بس دور أضيق ومحدد بدقة**، مو ملغى بالكامل.

**القرار:** المستخدم يبي نظام "بأكثر من عين" — كل نموذج مستقل إضافي يقرأ نفس اللوحة يرفع الثقة الفعلية للنتيجة النهائية. بدل التخلي عن PaddleX كلياً بسبب عائق التثبيت، نمشي بـ**خيار عزل البيئة** (خيار 2 من نقاش سابق):

1. **بيئة Python 3.12 منفصلة (`venv312`) مخصصة لـPaddleX بس**، معزولة تماماً عن `venv` الرئيسي (3.13، فيه PyTorch/CRNN). Python 3.12 موجود أصلاً على الجهاز (ما يحتاج تنزيل)، و`PyO3` (سبب فشل 3.13) يدعم 3.12 رسمياً فيفترض التثبيت ينجح هناك.
2. **صفر تبعية كود مباشرة بين البيئتين** — تحقّقنا فعلياً (`grep` على `ai_engine/`): ولا ملف يستورد `paddle` و`torch` مع بعض. التواصل بين النظامين يصير عبر ملفات (نتائج قراءة، أوزان) فقط، مو `import` مشترك.

**معمارية الاستدعاء: "استشارة عند الحاجة"، مو توازي كامل على كل لوحة:**
- PaddleX **ما يشتغل على كل لوحة بشكل افتراضي** — تشغيله على كل قراءة يضاعف زمن المعالجة بدون فائدة تناسب التكلفة لمعظم الحالات (اللي CRNN يقرأها بثقة عالية أصلاً).
- يُستدعى **فقط** لما CRNN يرجع بثقة منخفضة/بمنطقة رمادية — نفس منطق عتبات الثقة المعتمد أصلاً بخط الأنابيب (راجع مفهوم `needs_review.json` من تقييمات V1/V2/V3).
- لو PaddleX وCRNN **اتفقا** بالحالة الرمادية → يمر آلياً (تحقق متبادل رفع الثقة، نفس فكرة التحقق المزدوج عربي/إنجليزي بس بين نموذجين مختلفين هالمرة).
- لو **اختلفا** → يصعّد لمراجعة بشرية زي المعتاد (`needs_review`)، ما نخمّن.

**السبب الموثّق لهذا التصميم تحديداً (مو توازي كامل):** موديل PaddleX المفاين-تيون هيتدرب على **نفس الـ1011 لوحة** اللي CRNN يتدرب عليها — **مو مصدر بيانات مستقل حقيقي**. يعني سقف دقته المستقلة محدود بنفس حدود البيانات اللي يشترك فيها مع CRNN، فما يستاهل نعامله كمحرك أساسي مواز بكامل الكلفة. لكنه **يستاهل** كصوت ثانٍ بالحالات الصعبة تحديداً، لأن حتى لو البيانات مشتركة، معمارية الموديل ونقاط ضعفه مختلفة عن CRNN (مثال: PaddleX سبق نجح بقراءات عربية/إنجليزية مزدوجة CRNN ممكن يتعثر فيها بشكل مختلف) — الاختلاف المعماري هو مصدر القيمة المضافة، مو استقلالية البيانات.

**الحالة:** قرار معماري موثّق، **التنفيذ لم يبدأ بعد** (يحتاج أولاً: إنشاء `venv312`، إعادة محاولة تثبيت PaddleX عليه، تأكيد نجاحه، ثم بناء منطق الاستدعاء المشروط بالثقة بعد ما CRNN نفسه يكون جاهز ومقاس أداءه — الترتيب المنطقي: CRNN إنجليزي أولاً → عربي → تحقق مزدوج داخلي → عندها فقط نضيف استشارة PaddleX كطبقة فوقية).

---

## اعتماد معمارية CRNN مخصصة بـPyTorch لقراءة الأرقام

**القرار:** بناء شبكة CRNN من الصفر: **جذع CNN مشترك + رأسان مستقلان تماماً** (رأس عربي، رأس إنجليزي)، كل رأس بـCTC loss لحاله.

**السبب:** اللوحات اليمنية تكتب كل رقم مرتين (عربي وإنجليزي)، والاستقلال التام بين الرأسين ضروري لتفعيل **التحقق المتبادل**: لو الرأسان قرآ نفس الرقم رقمياً (بعد التطبيع) رغم إنهم شافوا صورتين مختلفتين تماماً (خط عربي هندي مقابل لاتيني) بدون تبادل معلومات بينهم أثناء القراءة، هذا دليل قوي على صحة القراءة (ثقة عالية حقيقية، مو مجرد رقم ثقة من موديل واحد). لو تبادلا معلومات (رأس واحد مثلاً)، فقدنا قيمة التحقق المستقل.

**ترتيب البناء الإلزامي (قرار منهجي، مو تفصيل تنفيذي عابر):**
1. **الرأس الإنجليزي لوحده أولاً** — أبسط (10 أرقام لاتينية معروفة الشكل، بيانات تدريب أوفر نسبياً)
2. **إضافة الرأس العربي** بعد التأكد من استقرار الجذع + الرأس الإنجليزي
3. **التحقق المتبادل** (منطق مقارنة القراءتين) كخطوة أخيرة، بعد التأكد من أداء كل رأس لحاله

**الحالة الحالية:** قرار معماري موثّق، **التنفيذ لم يبدأ بعد** (انظر "قرارات معلّقة" في `experiments.md`).

---

## إعادة تعريف كشف المخالفات كدرجة خطورة (severity score)

**القرار:** كشف المخالفات المرورية يُصمَّم كـ**درجة خطورة متدرجة**، لا تصنيف ثنائي (مخالفة / لا مخالفة).

**السبب:** لم يُوثَّق بتفصيل ضمن هذي الجلسة — قرار من جلسة تخطيط منفصلة. **يحتاج توثيق السبب والمعايير الفعلية لاحقاً** (ما هي مستويات الخطورة؟ كيف تُحسب؟).

---

## استنتاج نوع المركبة من اللون

**القرار:** استخدام لون المركبة كإشارة لاستنتاج نوعها.

**السبب:** لم يُوثَّق بتفصيل ضمن هذي الجلسة — قرار من جلسة تخطيط منفصلة. **يحتاج توثيق تفصيلي لاحقاً** (أي ألوان ترتبط بأي أنواع؟ ما مصدر هذا الافتراض؟).

---

## مفتاح المطابقة الأمنية المركّب

**القرار:** استخدام مفتاح مركّب (مو رقم اللوحة لحاله) للمطابقة الأمنية.

**السبب:** لم يُوثَّق بتفصيل ضمن هذي الجلسة — قرار من جلسة تخطيط منفصلة. **يحتاج توثيق المكوّنات الفعلية للمفتاح لاحقاً** (رقم اللوحة + أي عنصر ثاني؟ محافظة؟ لون؟ نوع مركبة؟).

---

## معمارية Offline-first

**القرار:** النظام يُصمَّم ليعمل بدون اتصال إنترنت كخط أساس (offline-first)، مو كإضافة لاحقة.

**السبب:** لم يُوثَّق بتفصيل ضمن هذي الجلسة — قرار من جلسة تخطيط منفصلة. **يحتاج توثيق الأثر التقني الفعلي لاحقاً** (تخزين محلي؟ مزامنة لاحقة؟ أي مكوّنات تتأثر؟).

> ⚠️ **ملاحظة صدق:** الأربعة قرارات أعلاه (الخطورة، نوع المركبة، المفتاح الأمني، offline-first) ذكرها المستخدم كقرارات موثّقة "بالمحادثة"، لكن التفاصيل الكاملة (الأسباب، المعايير، البدائل المرفوضة) جاءت من جلسة تخطيط خارج نطاق هذي الجلسة ولم تُنقل هنا بالكامل. وثّقتها كعناوين قرار بس عشان ما تضيع، وحطيت ملاحظة صريحة إنها تحتاج تفصيل بدل ما أختلق أسباب/معايير ما عندي دليل عليها فعلياً.

---

## تصحيح: نطاق خانات plate_number بأداة الوسم (1-6 مو 5-6)

**القرار الأصلي (خاطئ):** خطة التخطيط افترضت رقم اللوحة دايماً 5-6 خانات، وهذا كان التحقق (`validate_plate_number`) المطبّق أول ما بدأت جلسة الوسم الفعلية (1000 لوحة).

**التصحيح (2026-08-24، أثناء جلسة وسم حية):** المستخدم لاحظ وزميله أثناء الوسم الفعلي إن **رقم اللوحة ممكن يكون خانة واحدة بس** (مو 5-6 دايماً)، وإن **عدد الخانات ممكن يتطابق بين رقم المحافظة ورقم اللوحة بنفس اللوحة** (حالة واقعية، مو خطأ إدخال) — يعني ما نقدر نستخدم عدد الخانات أو التطابق بينهم كقاعدة تمييز صارمة إطلاقاً.

**الإصلاح:** `validate_plate_number` صار يقبل **1 إلى 6 خانات** (بدل فرض 5-6). `governorate` بقي زي ما هو (1-2 خانة، القيمة 1-22) — كان صحيح أصلاً. تأكدت عملياً ما فيه أي منطق يرفض بناءً على تطابق عدد الخانات أو تطابق القيم بين الحقلين (ما كان موجود أصلاً، تأكيد سلبي بس).

**الأثر العملي:** الخادم الشغّال أُعيد تشغيله فوراً (توقف ثوانٍ معدودة، صفر فقدان بيانات — `labels.json` محفوظ بالكامل، تحقق بعدد السجلات قبل/بعد). طُلب من المستخدمين المتصلين عمل Refresh مرة وحدة.

### إجراء تصحيحي تابع: إرجاع صور استُبعدت بسبب الـbug لقائمة الانتظار

بعد الإصلاح مباشرة، تبيّن إن annotator واحد (MA) اضطر يضغط "استبعاد/غير واضح" على صور صالحة فعلياً لأن `plate_number` القصير كان يُرفض قبل الإصلاح. أُرجعت **28 صورة** (كل الاستبعادات من مصدر غير `legacy_migration`/`pilot` بين `2026-08-23T23:51:48Z` — أول تشغيل فعلي للجلسة — و`2026-08-24T00:09:35Z` — إعادة التشغيل بعد الإصلاح) لحالة "غير موسومة".

**قيد صريح بالطريقة:** الأداة ما تسجّل القيمة اللي كتبها المستخدم قبل الرفض، فما فيه دليل مباشر لكل صورة لحالها. الاعتماد كان على دليل ظرفي قوي: **كل الـ28 من نفس الشخص (MA)** بمعدل زمني متلاحق (5-90 ثانية) طول نافذة الخلل بالكامل — نمط يطابق اصطدام متكرر بالـbug، مو مراجعة متأنية. annotator الثاني (MN) ما ظهر إطلاقاً بهذي القائمة. **القرار: أُرجعت كل الـ28 بدون استثناء** بدل محاولة فصل دقيق غير ممكن تقنياً — الخطأ الأأمن هنا إعطاء فرصة مراجعة ثانية أكثر من فقدانها. نسخة احتياطية كاملة أُخذت قبل أي تعديل (`backups/labels_pre_revert_*.json`). العداد تحدّث فوراً بدون حاجة لإعادة تشغيل ثانية (الخادم يقرأ `labels.json` فريش بكل طلب).

**الدرس المستفاد:** أي افتراض بخطة التخطيط الأصلية عن نطاقات/صيغ البيانات (خصوصاً لو مبني على توقع نظري لا عيّنة فعلية) لازم يُتحقق منه بأسرع وقت ممكن مقابل بيانات حقيقية — هنا انكشف الخطأ بعد بدء جلسة وسم حقيقية على نطاق واسع، مو أثناء التخطيط.

---

## قرارات تقنية أصغر (من هذي الجلسة، بدليل مباشر)

### opencv-contrib-python بدل opencv-python أو opencv-python-headless
**السبب:** `paddlex[ocr-core]` يتطلب تحديداً `opencv-contrib-python==4.10.0.84`. جرّبنا opencv-python-headless (كسر GUI) ثم opencv-python العادي (كسر paddlex) قبل ما نكتشف إن opencv-contrib-python فيها GUI كامل **و**تلبي متطلب paddlex بنفس الوقت — قرار وحيد يرضي الطرفين.

### `enable_mkldnn=False` إجباري مع أي كائن PaddleOCR/TextDetection/TextRecognition على هذا الجهاز
**السبب:** خطأ `NotImplementedError: ConvertPirAttribute2RuntimeAttribute` من محرك oneDNN عند استخدام الإعداد الافتراضي على CPU هذا الجهاز تحديداً. تكرر مرتين (مرة بخط det+rec الكامل، مرة بكلاس `TextDetection` المستقل) — قاعدة عامة الآن: أي استخدام جديد لأي كلاس PaddleOCR لازم يمرر هذا الإعداد.

### تصنيف "أضيق صندوق = محافظة" بدل الاعتماد على محتوى النص المقروء
**السبب:** رقم المحافظة دايماً أقصر (1-2 خانة) من رقم اللوحة (5-6 خانات)، فعرض الصندوق البصري (مو دقة القراءة) هو الفاصل الأوثق — يشتغل حتى لو OCR نفسه غلط، لأنه معلومة هندسية بحتة من مرحلة الكشف. ⚠️ لم يُختبر إحصائياً بثقة كافية بعد (انظر قرارات معلّقة بـ`experiments.md`).

### val.txt يبقى على مستوى اللوحة الكاملة، train.txt ينقسم لكل صندوق
**السبب:** الهدف الحقيقي "هل طلع رقم اللوحة الصحيح كامل؟" — لو قسّمنا الـval لقطعتين، نقيس مهمة أسهل مصطنعة وترجع دقة متضخمة غير واقعية. الـtrain يستفيد من التقسيم (أمثلة تدريب أنظف وأكثر)، لكن الـval يجب يطابق طريقة الاستخدام الفعلية.

### أداة الوسم: stdlib `http.server` بدل Flask/Streamlit
**السبب:** ما كانت أي منهم مثبتة، والمهمة بسيطة (صفحة واحدة + API صغير) — تجنّب تبعية إضافية غير ضرورية.

### أداة الوسم: نظام حجز in-memory بدل قفل على مستوى الملف
**السبب:** كافي لعدد مستخدمين صغير (شخص-شخصان بهذي المرحلة)، وبسيط، مع انتهاء صلاحية تلقائي للحجوزات المهجورة (5 دقائق) عشان صورة ما تعلق مرة واحد يقفل المتصفح بدون ما يخلص.

---

## تقييم كفاية بيانات الوسم (1011 لوحة) لبدء رأس CRNN الإنجليزي

**السؤال:** بعد جلسة الوسم الكبيرة (2026-08-24، انظر `experiments.md`)، عندنا **1011 لوحة موسومة صالحة** إجمالاً. هل كافية لبدء تدريب رأس CRNN الإنجليزي الأول (أول خطوة بترتيب البناء المتفق عليه)؟

**التقييم الصادق: كافية للبدء (proof-of-concept/baseline)، غير كافية للوصول لهدف 95% لحالها.**

**لماذا تكفي للبدء:**
- المهمة بسيطة نسبياً (10 أصناف فقط: أرقام 0-9، سلاسل قصيرة 1-6 خانات) — أبسط بكثير من التعرف على نص عام (مقارنة بـ747 رمز كانت تغطيها `arabic_PP-OCRv5_mobile_rec`).
- موديل CRNN مخصص من الصفر (جذع CNN بسيط + رأس CTC) بمهمة بهذا الحجم يحتاج بيانات أقل بكثير من فاين-تيون موديل ضخم عام الغرض.
- مع الأوغمنتيشن (albumentations: دوران، إضاءة، ضبابية — نفس الاستراتيجية المستخدمة بتحضير بيانات PaddleX سابقاً) يمكن مضاعفة التنوع الفعلي عدة أضعاف.
- 1011 مثال كافية تماماً لاختبار إن خط الأنابيب كامل (تحميل بيانات → تدريب → CTC decode → تقييم) يشتغل صح ويتقارب، وهذا الهدف الحقيقي لأول خطوة بترتيب البناء.

**لماذا مو كافية لوحدها للهدف النهائي (95%):**
- 1011 مثال قليل نسبياً لموديل يتعامل مع تنوع واقعي كبير (زوايا، إضاءة، جودة كاميرا هاتف، انضغاط واتساب) شفناه فعلاً بنسبة الاستبعاد العالية (52.7% من كل الصور المعروضة، حتى بعد فلترة آلية للضبابية).
- ما فيه ضمان توزيع متوازن لكل الأرقام (0-9) وأطوال السلاسل (1-6 خانة) بالعينة الحالية — يحتاج فحص لاحقاً قبل التدريب.

**التوصية:** ابدأ التدريب بالبيانات الحالية (1011) الآن — مو انتظار جولة وسم ثانية قبل التجربة. بعد أول تدريب فعلي، قيّم أنماط الفشل الفعلية (أي أرقام/أطوال تتعثر أكثر) وقرر الحاجة لوسم إضافي **مستهدف** (active learning) بدل تخمين رقم أكبر مسبقاً بدون دليل.

---

## System Architecture Decisions (2026-08-26)

### 1. Authentication & RBAC
- AD-1.1 — Four fixed roles (traffic officer, security officer, manager, super-admin), RBAC + JWT. Fixed tiers match the real organizational hierarchy and keep the panel-escalation ladder well-defined.
- AD-1.2 — Traffic officers see violations only in their own geographic zone; no blacklist access. Jurisdiction-scoping enforces need-to-know.
- AD-1.3 — Security officers own blacklist writes, blacklist-hit alerts, and live tracking. Wanted-vehicle handling is a security function; separating write authority creates accountability.
- AD-1.4 — Managers oversee a full region and adjust severity-scoring weights (versioned). Weight changes are a policy decision, so they sit with regional management.
- AD-1.5 — Super-admin holds user management, audit-log access, threshold configs, and responder-entity administration. Concentrating configuration authority keeps every policy change traceable to a person.
- AD-1.6 — Mandatory append-only audit log for every security-relevant query/lookup. Stated ethical requirement: no use of the system without an auditable trace.
- AD-1.7 — Incident alerts are exempt from role-scoping: everyone in the camera's zone receives them. Public safety outranks role boundaries; acknowledgments are still audit-logged.

### 2. Database & Blacklist Matching
- AD-2.1 — Matching key is the COMPOSITE (governorate_code, plate_number), never plate_number alone; enforced by combined unique index uq_blacklist_gov_plate. The same plate_number legitimately exists in different governorates; matching on number alone would wrongly flag innocent drivers.
- AD-2.2 — governorate_code is constrained to its true valid range 1..22 (1 or 2 digits); plate_number ranges 1-6 digits; the two are separately labeled source fields, and NO length-based disambiguation is used anywhere between them. Their digit-counts can still coincide (e.g. governorate 12 vs. a 2-digit plate number), so length can never be used to tell them apart — but the DB-level check constraint on governorate_code must be 1..22, not merely "1-6 digits," or the schema would silently accept impossible governorate values.
- AD-2.3 — Matching is fully automatic with a <50ms target (composite index + Redis hot cache); officer receives the result, never searches manually. Manual lookup adds latency and undermines the audit guarantee.
- AD-2.4 — Partial reads are never dropped and never treated as firm matches: auto-routed to PaddleX consultation immediately, and if still unresolved shown as "suspected match needing visual confirmation" with source image, visually distinct from a confirmed match. Dropping loses real hits; firm-matching creates false accusations.
- AD-2.5 — Vehicle type is derived from plate color only, stored as a field and exposed as a search filter. Color classification is more robust than text reading and legally encodes the class.
- AD-2.6 — Every automated decision logs, at decision time: confidence value, threshold in effect, and path taken. These facts cannot be reconstructed later.
- AD-2.7 — Threshold configs are versioned per module and independently adjustable. Modules have opposite error-cost profiles.

### 3. Plate Reading & Confidence-Aware Escalation
- AD-3.1 — YOLOv8n detector is done and frozen (mAP50 99.4%); not redesigned.
- AD-3.2 — Custom CRNN with shared CNN trunk and two fully independent heads (Arabic-Indic, Western digits), CTC loss; strict build order: English head first → Arabic head → cross-verification with English weighted higher on disagreement. Independent heads produce two genuinely uncorrelated readings, enabling real cross-verification. English-head baseline as of this decision (verified on disk, `outputs/crnn_english_v2/training_log.csv`): 21.2% exact-match (0.2119 at epoch 164/200) — measured on the fixed 151-image validation split held out from the 1011 labeled plates (860 train / 151 val), up from 7.3% before hyperparameter tuning. Still far below the >= 95% target; the head is a working baseline, not a finished component. **UPDATE (2026-08-27/29, see `experiments.md`):** both heads have since been retrained/first-trained on the full 2423-plate dataset with the same fixed val split (AD-3.9) — English 56.95% exact-match (epoch 180), Arabic-Indic 65.56% exact-match (epoch 177), both still working baselines, not finished components; cross-verification logic (step 3 of the build order) has not started.
- AD-3.3 — PaddleOCR/PaddleX demoted to secondary "consultation" layer in an isolated Python 3.12 venv. Python 3.13 blocked PaddleX's onnx/tokenizers build; isolation revives its value without contaminating the main environment.
- AD-3.4 — PaddleX is consulted ONLY when CRNN confidence is in the gray zone, never on every plate. Graduated-escalation principle applied to models.
- AD-3.5 — Ambiguous reads go to a panel of EXACTLY 3 employees at the SAME permission tier — not broadcast. Broadcasting recreates the "ignored alert" problem via diffusion of responsibility.
- AD-3.6 — Reviewers' answers are hidden until each submits independently. Visible answers anchor later reviewers — same independence-then-compare principle as the CRNN dual heads.
- AD-3.7 — 2-of-3 agreement auto-adopts and closes immediately; 3-way disagreement escalates to the next-higher tier.
- AD-3.8 — Every human reading is stored with its source image and periodically exported as retraining data. "A system that learns from its own mistakes."
- AD-3.9 — The English and Arabic heads train on the SAME labeled dataset and the SAME fixed validation split, always — never separate or subset data, and never an "English-only" labeling round. This applies retroactively to every future labeling session too: even a round whose stated purpose is improving the English head still becomes shared training data for both heads the moment it lands, with no carve-out. Confirmed on-disk (`outputs/ocr_eval/crops/*`): every existing plate crop already shows BOTH scripts (Arabic-Indic row + Western row) in the same image, and the existing western `plate_number`/`governorate` labels convert 1:1 to Arabic-Indic digit strings by simple character mapping — so the Arabic head's initial training set is bootstrapped from the current 2423 labeled plates with zero new labeling required, not a separate collection effort.

### 4. Violation Severity
- AD-4.1 — Severity is a continuous SCORE, not binary; officers see violations ranked by severity. Binary alerts would generate thousands of daily notifications officers would ignore within a week.
- AD-4.2 — Scoring factors describe CONTEXT, not the vehicle: congestion (auto-measured), flow impact (DeepSORT: did nearby vehicles stop/swerve), sensitive location (per camera), time-of-day coupled with location. Context determines actual danger.
- AD-4.3 — Weights: fixed initial values with periodic HUMAN-REVIEWED updates; automatic learning from officer behavior is deliberately rejected. Auto-learning would institutionalize officer bias.
- AD-4.4 — Every violation record stores the exact weight-config VERSION it was scored under. Otherwise violations months apart are silently compared under different criteria.
- AD-4.5 — Scoring formula/weights adjustable from admin panel, extensible to future factors. Policy tuning must not require a redeploy.

### 5. Incident Detection
- AD-5.1 — Incidents are fully separate from violations, own alert path, never enter the severity-ranked queue. "Golden hour" human-safety dimension must interrupt, not wait in queue.
- AD-5.2 — Intrusive alert: full-screen interrupt, sound, dismissible only by explicit acknowledgment; target latency <= 5 seconds from occurrence (matches the submitted proposal).
- AD-5.3 — Escalation is INVERTED vs. plates/violations: uncertainty -> send immediately, verify after. Threshold deliberately low/sensitive — a documented deliberate decision. False alarm costs a minute; missed incident costs lives.
- AD-5.4 — Hybrid two-stage detection: fast motion-anomaly filter -> CNN video classifier only on flagged clips. Reduces compute cost and false-alarm rate together.
- AD-5.5 — Alert package includes clip, location, timestamp, and involved plates via on-demand ALPR — failed plate read NEVER discards the incident.
- AD-5.6 — Incident alerts reach EVERYONE in the camera's zone regardless of role; acknowledgments audit-logged.
- AD-5.7 — Classifier trained on general foreign/public datasets (no labeled Yemeni incident data) — documented domain gap; threshold independently adjustable, recalibration expected post-deployment.
- AD-5.8 — Target incident classification accuracy >= 85%, deliberately below the >= 95% plate-reading target (matches the submitted proposal). Prioritizes recall over precision.

### 6. Emergency Response Protocol
- AD-6.1 — Abstract ResponderEntity: no structural distinction between police/hospital/health center — entity_type is a DATA field; business logic never branches on it. Adding a hospital later = one table row, not a code change.
- AD-6.2 — Escalation is SEQUENTIAL to the single nearest entity, 60-90s timer; on expiry moves to next entity, notifies previous of reassignment. Broadcasting causes diffusion of responsibility.
- AD-6.3 — Three acknowledgment states: "En route" (closes escalation, alert stays visible tagged), "Busy" (logged decline, immediate advance), timer expiry (logged neutral non-event, advance).
- AD-6.4 — System documents, never judges: neutral evidence log (Sent/Delivered/Acknowledged/Reassigned + times) plus transport-level delivery receipt; producible to medical board/judiciary.
- AD-6.5 — Per-camera 30s rolling circular buffer; incident clip = 10s before + 10s after.
- AD-6.6 — Clip is deliberately low-quality/compressed, served as instantly-opening link; full-quality original stays local. Decision-making tool, not archive; Yemen's weak internet makes compression a hard requirement.
- AD-6.7 — No approval gate on clip access; every open audit-logged; auto-deletion after case closure or retention period.
- AD-6.8 — Two independent threshold fields: internal (police) lower, medical-entity higher. False internal alarm costs a minute; false medical alarm dispatches an ambulance unnecessarily.
- AD-6.9 — Readiness, not connection: full external send path implemented end-to-end against a MockChannel dispatcher; only the real receiving endpoint is absent. Documented POST /api/v1/incident-alert endpoint with payload schema + per-entity auth key prepared. Acceptance standard: integration = "enter data + hand over an API key," zero code changed.

### 7. Extensibility — Adapter Pattern (Notification Channels)
- AD-7.1 — Single abstract interface NotificationChannel.send(entity, alert_payload) -> DeliveryReceipt; core calls send() only, never knows channel or receiver identity.
- AD-7.2 — Independent adapters: InternalDashboardChannel (WebSocket — only one active now), WebPortalChannel, SmsChannel, RestApiChannel, MockChannel.
- AD-7.3 — Adapter selection is data-driven via a registry keyed on channel_type; NO if/switch on entity or channel type in business logic — ever.
- AD-7.4 — Every adapter returns the identical DeliveryReceipt shape. Uniform results let escalation logic work identically across every channel.
- AD-7.5 — Entity row holds everything needed to deliver (channel_type + flexible channel_config); new code only for a genuinely new channel TYPE, and then only the adapter. Final criterion: hospital on SMS + another on API + a third on web portal, all via data entry, zero logic changes.

### 8. Offline-First & Deployment
- AD-8.1 — Offline-first is MANDATORY: local edge queue per camera site, automatic sync on reconnect. Yemen's power/internet are unstable.
- AD-8.2 — Zero dependency on external/cloud services; zero data leaves local infrastructure; operates entirely within the national network ("digital sovereignty").
- AD-8.3 — Fixed stack: FastAPI, PostgreSQL, Redis, WebSocket, React.js, JWT + HTTPS/SSL, Docker.
- AD-8.4 — Model versions are first-class records; every detection/read/incident references the model version that produced it; panel corrections feed periodic retraining.

### 9. Security Hardening

- AD-9.1 — Access tokens are short-lived JWTs (5-15 min) paired with a server-managed, rotating refresh token; refresh-token reuse triggers family-wide invalidation (every token in that refresh chain is revoked). Rejected: long-lived or non-revocable JWTs — a stateless JWT alone cannot be invalidated before its own expiry, so a compromised token would stay valid for its full lifetime regardless of any server-side action. Current OWASP (2024+) standard pattern.
- AD-9.2 — Argon2id, not bcrypt, for password hashing. Rejected: bcrypt — not memory-hard, so GPU/ASIC-parallel cracking scales cheaply against it; Argon2id is the current OWASP Password Storage Cheat Sheet primary recommendation.
- AD-9.3 — Redis is hardened beyond requirepass: a dedicated, least-privilege ACL user per service (not one shared password with full rights), TLS in transit, CONFIG/FLUSHALL/MODULE LOAD/DEBUG disabled or renamed, bound only to the internal network interface (never 0.0.0.0), protected-mode on. Rejected: requirepass alone — a single shared secret grants every connecting service full admin rights, so one compromised service compromises Redis entirely; ACL scoping contains the blast radius instead.
- AD-9.4 — Docker images follow the CIS Docker Benchmark: non-root user in every Dockerfile, --cap-drop=ALL with only the specific capabilities a container actually needs added back, read-only root filesystem where the workload allows it, slim/distroless base images (e.g. python:3.12-slim) instead of full distributions, Trivy image scanning gated into CI before every deploy. Rejected: default root-user, full-capability, full-distro images — each needlessly enlarges the container's attack surface; this gives AD-8.3's Docker commitment an explicit security baseline instead of leaving it unspecified.
- AD-9.5 — Secrets management under the offline-first constraint (extends AD-8.1 / AD-8.2): a self-hosted internal CA plus a documented manual rotation procedure. Rejected: standard HashiCorp-Vault-style automatic rotation — it defaults to an internet-connected external CA, which would silently reintroduce the exact external dependency AD-8.2 rules out ("zero dependency on external/cloud services") inside an isolated deployment.
- AD-9.6 — Zero Trust between internal services per NIST SP 800-207: mTLS on backend<->postgres and backend<->redis, enforced even within the same local network. Rejected: perimeter-firewall-only trust — it implicitly assumes the internal network itself cannot be compromised, which is exactly the assumption NIST SP 800-207 rejects.
- AD-9.7 — WebSocket connections re-validate token validity periodically and on every reconnect, not only at the initial handshake. Rejected: handshake-only validation — a token can expire or be revoked mid-session while a long-lived WebSocket connection stays open regardless; a common real-world vulnerability class.
