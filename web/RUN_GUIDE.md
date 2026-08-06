# دليل تشغيل الواجهة — JIHAD Mission Control

الواجهة هي تطبيق **Vue 3 + Vite + TypeScript** موجود في مجلد `web`، وتعتمد على
خادم خلفي (Backend) من نوع **FastAPI** يعمل بشكل منفصل على المنفذ `8000`.

---

## التشغيل بضغطة زر (كتطبيق) — موصى به

بدل تشغيل الخادم والواجهة يدوياً، ثبِّت أيقونتَي «تشغيل / إيقاف» مرّة واحدة:

```bash
tools/app/install.sh          # يضيف أيقونة «JIHAD» و«Stop JIHAD» لقائمة التطبيقات
tools/app/install.sh --desktop # (اختياري) يضع أيقونة على سطح المكتب أيضاً
```

ثم ابحث عن **JIHAD** في قائمة التطبيقات:

- **JIHAD** — يشغّل كل شيء بالترتيب الصحيح (توليد الكود → الخادم → انتظار
  `/api/health` → الواجهة) ثم يفتح نافذة التطبيق تلقائياً على `127.0.0.1:5173`.
- **Stop JIHAD** — يوقف كل شيء ويحرّر المنافذ (يقتل عامل `--reload` اليتيم أيضاً).

من الطرفية مباشرةً:

```bash
tools/app/jihad.sh start    # تشغيل + فتح التطبيق
tools/app/jihad.sh stop     # إيقاف كامل
tools/app/jihad.sh status   # هل الخادم/الواجهة يعملان؟
tools/app/jihad.sh logs     # متابعة السجلّات الحيّة
```

> تُحفظ ملفّات PID والسجلّات تحت `.run/`. تسجيل الدخول الافتراضي: `operator` / `operator`
> (صلاحية الجلسة مُمدّدة إلى 30 يوماً فلا يُطلب الدخول في كل مرّة).

---

## المتطلبات المسبقة

- **Node.js** (يُفضّل إصدار 18 أو أحدث) و **npm**
- **Python 3** مع حزمة `uvicorn`
- تشغيل الأوامر من جذر المشروع: `/home/yoga/FULL/m13`

---

## 1. تثبيت الاعتماديات (أول مرة فقط)

```bash
cd web
npm install
```

---

## 2. تشغيل الخادم الخلفي (Backend)

من جذر المشروع `/home/yoga/FULL/m13`، شغّل خادم FastAPI على المنفذ `8000`:

```bash
PYTHONPATH=py_glue python3 -m uvicorn m13_py.server:app --port 8000
```

> يجب تشغيل الخادم الخلفي **قبل** فتح الواجهة حتى تعمل الـ API والبيانات الحية.

---

## 3. تشغيل خادم التطوير للواجهة (Frontend)

```bash
cd web
npm run dev
```

الواجهة ستعمل على: `http://127.0.0.1:5173`

ويتم تمرير الطلبات (Proxy) كالتالي:

| المسار   | الوجهة                              | الوصف             |
| -------- | ----------------------------------- | ----------------- |
| `/api/*` | `http://127.0.0.1:8000/api/*`       | واجهة FastAPI      |
| `/ws/*`  | `ws://127.0.0.1:8000/ws/*`          | بث التيليمتري الحي |

---

## أوامر إضافية مفيدة

| الأمر                 | الوصف                                   |
| --------------------- | --------------------------------------- |
| `npm run build`       | بناء نسخة الإنتاج (مع فحص الأنواع)       |
| `npm run preview`     | معاينة النسخة المبنية (المنفذ `4173`)    |
| `npm run typecheck`   | فحص الأنواع باستخدام `vue-tsc`           |
| `npm run lint`        | فحص الكود (ESLint)                       |
| `npm run format`      | تنسيق الكود (Prettier)                   |
| `npm run test`        | تشغيل اختبارات الوحدة (Vitest)           |
| `npm run test:watch`  | اختبارات الوحدة بوضع المراقبة            |
| `npm run e2e`         | اختبارات الطرف-إلى-طرف (Playwright)      |
| `npm run e2e:ui`      | اختبارات E2E بواجهة رسومية               |
| `npm run e2e:debug`   | اختبارات E2E بوضع التصحيح                |

---

## ملخص التشغيل السريع

```bash
# 1) الخادم الخلفي (من جذر المشروع)
PYTHONPATH=py_glue python3 -m uvicorn m13_py.server:app --port 8000

# 2) الواجهة (في طرفية أخرى)
cd web
npm run dev
```

ثم افتح المتصفح على: `http://127.0.0.1:5173`



cd /home/yoga/FULL/m13 && ./web/dev.sh


# Backend
cd /home/yoga/FULL/m13/py_glue && python3 -m uvicorn m13_py.server:app --port 8000 --reload --reload-dir py_glue
# Frontend (نافذة/terminal ثانية)
cd /home/yoga/FULL/m13/web && npm run dev