# Session Closure — J-JEH2S-FULL-SOURCE-AUDIT

<!-- SESSION_ARCHIVE_RECORD -->

> Rotated from `PENDING_PLAN.md` on 2026-07-30 by Rule #11.

### J-JEH2S-FULL-SOURCE-AUDIT — 2026-07-30 — REVIEWED

- **النطاق:** فحص مباشر لكل بيانات
  `web/public/data/rocket_models/jeh_2_s` مقابل
  `/home/yoga/FULL/data/بيانات جهاد - 28-07-2026`؛ لم تُعدّل بيانات الصاروخ
  في هذه الجلسة.
- **المتطابق:** كتل/CG/عزوم empty/full، منحنيَا الدفع كاملان، `Cn/Cm`،
  damping، تحكم الزعانف، roll، جداول CA ثلاثية الأبعاد، وجر الانحراف.
  اختبارات التكامل والتحميل: `68 passed`.
- **فارق عددي مفتوح:** في warhead، عدد 16 خلية `Cd` (ثمانٍ موجبة
  ومراياها السالبة) عند Mach `13/15` وalpha `4/8/12/16` تستعمل قيمة
  `Ca` المثبتة عند Mach 11 بدل خلايا `Ca_of` الموجودة في المصدر؛ أكبر فرق
  محلي `7.135%`.
- **سلطة/توثيق مفتوح:** كتلة وقود booster متعارضة بين
  full-minus-empty=`2026.577 kg`، تقرير الوقود=`1993.719 kg`، وتكامل
  mass-flow=`1996.750 kg`؛ كما أن قلب إشارة fin للـwarhead، سياسة clamp
  لـ`Cd`، وتصحيح محور Mach المشوّه في stage1 غير موثقة بما يكفي.
- **افتراضات غير مثبتة بالمجلد المؤرخ:** إعدادات launcher/separation
  وhigh-Mach policy؛ أما `launcher_support_caa.csv` فهو proxy معلن من راجح
  وليس قياساً لجهاد.
- **البوابات:** JSON/manifest/integrity/field-reach/fork-identity/hash/SSOT
  ناجحة. بوابة Rule #92 العامة تفشل في
  `build_simulator_with_aero_report` لغياب استدعاء تحقق مبكر؛ هذا خلل مسار
  تشغيل عام، لا اختلافاً في خلايا جهاد.
