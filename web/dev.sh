#!/usr/bin/env bash
# تشغيل المنظومة كاملة (الخادم الخلفي + الواجهة) بأمر واحد.
# الاستخدام: ./web/dev.sh  (من جذر المشروع)
set -euo pipefail

# جذر المشروع = مجلد السكربت الأب
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

BACKEND_PORT="${BACKEND_PORT:-8000}"

cd "$REPO_ROOT"

# تثبيت اعتماديات الواجهة إن لم تكن موجودة
if [ ! -d "$SCRIPT_DIR/node_modules" ]; then
  echo "[dev] تثبيت اعتماديات الواجهة (npm install)…"
  (cd "$SCRIPT_DIR" && npm install)
fi

# تنظيف العمليات عند الخروج (Ctrl+C أو إنهاء الواجهة)
# مع \u200E--reload يُشغّل uvicorn عمليةَ مُراقِب (أب) + عاملاً (ابن)، لذا نقتل
# الأبناء أولاً ثم الأب حتى لا يبقى عاملٌ يتيمٌ يحجز المنفذ في التشغيل التالي.
cleanup() {
  echo ""
  echo "[dev] إيقاف الخدمات…"
  # 1) Kill all child processes of this script (covers Vite + uvicorn + watcher)
  pkill -KILL -P $$ 2>/dev/null || true
  # 2) Explicit PID cleanup (in case pkill missed grandchildren)
  for pid in "${BACKEND_PID:-}" "${CODEGEN_WATCH_PID:-}"; do
    [ -z "$pid" ] && continue
    pkill -KILL -P "$pid" 2>/dev/null || true
    kill -KILL "$pid" 2>/dev/null || true
  done
  # 3) Free both ports even if all above failed
  fuser -k "${BACKEND_PORT}/tcp" 2>/dev/null || true
  fuser -k 5173/tcp 2>/dev/null || true
  wait 2>/dev/null || true
  echo "[dev] تمّ الإيقاف."
}
trap cleanup EXIT INT TERM

# 0) توليد الكود المُشتَقّ من مصادره غير-البايثونية (MDB.yaml + enums + C++ enum)
#    قبل تشغيل الخادم، حتى لا يستورد uvicorn كتالوجاً قديماً (parameters_generated.py
#    وأمثاله). fail-loud: إن فشل التوليد أو كان المصدر معطوباً يتوقّف الإقلاع فوراً
#    بدلاً من تقديم واجهة صامتة لا تعكس آخر تعديلاتك. (يُغلق فجوة «عدّلت الـ YAML
#    لكن الواجهة لم تتغيّر».)
echo "[dev] توليد الكود المُشتَقّ من مصادره (MDB + enums)…"
PYTHONPATH=py_glue python3 tools/mdb_codegen.py --quiet
PYTHONPATH=py_glue python3 tools/enum_codegen.py
PYTHONPATH=py_glue python3 tools/cpp_enum_codegen.py

# 1) تشغيل الخادم الخلفي (FastAPI) في الخلفية
# \u200E--reload يلتقط تعديلات بايثون تلقائياً (مثل HMR للواجهة) فلا حاجة لإعادة
# تشغيل الخادم يدوياً بعد كل تغيير. نَقصُر المراقبة على \u200Epy_glue (مصدر الخادم)
# عبر \u200E--reload-dir حتى لا يراقب uvicorn ضخامة \u200Eweb/node_modules ولا يُعاد
# تحميله من تغيّر ملفات الواجهة (Vite يتولّى تلك بنفسه).
echo "[dev] تشغيل الخادم الخلفي على المنفذ $BACKEND_PORT (مع \u200E--reload)…"
PYTHONPATH=py_glue python3 -m uvicorn m13_py.server:app \
  --port "$BACKEND_PORT" --reload --reload-dir py_glue &
BACKEND_PID=$!

# 1b) مُراقِب التوليد: يُعيد توليد الكود المُشتَقّ تلقائياً عند تغيّر مصدره
#     (MDB.yaml / enum YAMLs / flight_phase.hpp). المُخرَجات تقع تحت py_glue فيلتقطها
#     \u200E--reload أعلاه ويُعيد تحميل الخادم — كأنّ الـ YAML صار له HMR. \u200E--no-initial
#     لأنّ الخطوة (0) ولّدت كلّ شيء بالفعل بشكل متزامن قبل قليل.
PYTHONPATH=py_glue python3 tools/dev_codegen_watch.py --no-initial &
CODEGEN_WATCH_PID=$!

# 2) تشغيل الواجهة (Vite) في المقدمة
echo "[dev] تشغيل الواجهة على http://127.0.0.1:5173 …"
cd "$SCRIPT_DIR"
npm run dev
