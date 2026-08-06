# TODO — إصلاح دقة اختيار الإحداثية والارتفاع من الخريطة (Stage 2)

- [x] مراجعة `web/src/views/stage2/MissionWizardLayout.vue` لفهم مسار `onMapPick`.
- [x] مراجعة `web/src/components/cesium/MissionMap.vue` لفهم مصدر lat/lon/alt من النقر.
- [x] تعديل `MissionMap.vue` لتحسين دقة الالتقاط (استخدام التقاط globe/terrain أدق بدل pickEllipsoid فقط إن لزم).
- [x] تعديل `MissionWizardLayout.vue` لاستخدام ارتفاع النقرة عند صلاحيته مع fallback إلى `fetchElevation`.
- [x] تحديث/إضافة اختبار في `web/src/views/stage2/__tests__/MissionWizardLayout.map_pick.spec.ts`.
- [ ] تشغيل الاختبارات المرتبطة والتأكد من النجاح.
