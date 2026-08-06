> Rule #62 — Registry Taxonomy Governance (No Free-Form `kind:` Values)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #62 — Registry Taxonomy Governance (No Free-Form `kind:` Values)

> أُسِّسَت **2026-06-04** بَعد rule-system audit كَشَفَ انفلات قيم
> `kind` و`status`. في **2026-07-31** أُغلِق هذا الخلل بالكامل لسجل
> `MOCK_DEBT`: schema v2 بتصنيف مغلق وشظايا محدودة الحجم وبوابة حاجبة.
> تبقى التغطية الشاملة للسجلات الأخرى gap مستقلة كما هو مصرح في
> `_ENFORCEMENT.yaml::gap::62`.

#### القاعِدَة في سَطر واحِد

> **«كُلّ registry YAML يَجِب أن يَحوي `taxonomy:` block يُعَرِّف الـ
> canonical enum لِكُلّ field categorical. بوابة مخصصة ترفض أي قيمة خارجه،
> وتطور التصنيف يتطلب schema bump + migration tool. لا يجوز ادعاء أن
> `check_registry_taxonomy.py` يفرض enums لسجل لا يفحصها فعليًا.»**

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السُلوك |
|---|---|
| Registry YAML جَديدَة | يَجِب header `taxonomy:` block يُعَرِّف enum لِكُلّ categorical field |
| Entry بِـ `kind:`/`status:` خارِج الـ enum | CI gate يَفشَل بِـ رِسالَة واضِحَة: «kind `foo_bar_baz` غَير في enum [allowed1, allowed2, ...]» |
| Taxonomy evolution | schema version bump + migration tool (`tools/migrate_<registry>_v<N>_to_v<N+1>.py`) في نَفس الـ commit |

#### Founding instances + violations

| Registry | Total entries | Distinct `kind:` values | Rule #7/founding canonical | Excess |
|---|---|---|---|---|
| `MOCK_DEBT.yaml` (لقطة التأسيس) | 324 | **60+** | ~9 | **51+ outliers** |
| `APPROXIMATION_REGISTRY.yaml` | ~12 | 2 | 2 (`advisory_only`/`decision_ok_after_parity`) | 0 ✅ |
| `QUANTITY_HANDOFF.yaml` | 6 | 3 | 3 (per Rule #41) | 0 ✅ |
| `WORKFLOW_GATE_REGISTRY.yaml` | 9 | 1 status field | TBD | TBD |

#### Anti-patterns (MOCK_DEBT founding violations)

```yaml
# ❌ 60+ free-form kind: values, no schema enforcement
- id: foo
  kind: webgl_driver_noise          # ← ad-hoc
- id: bar
  kind: vehicle_in_memory_storage   # ← ad-hoc
- id: baz
  status: phases_a_b_c_d_e_f_landed_full_rollout_complete  # ← nonsense

# ❌ Inconsistent status syntax
- status: open
- status: OPEN
- status: "open  # comment trails"
- status: |
    multiline
```

#### Enforcement

- **النمط المنفذ لسجل MOCK_DEBT**:

```yaml
schema_version: 2
registry_type: mock_debt_manifest
taxonomy:
  lifecycle: [active, archive]
  domain: [core, embedded, governance, server, ui, general]
  kind: [/* القائمة السلطوية المغلقة */]
  status:
    active: [open, partial, documented_residual, open_permanent]
    archive: [closed]
limits:
  max_shard_bytes: 262144
  max_active_entries: 300
active_shards: [/* path + domain + entry_count + byte_count + sha256 */]
archive_shards: [/* path + domain + entry_count + byte_count + sha256 */]
```

- **`tools/check_mock_debt_registry.py`** يفرض فعليًا على MOCK_DEBT:
  التصنيف، lifecycle، IDs، حدود الحجم والعدد، بصمات الشظايا، ترتيب IDs،
  alias `remove_session`، حداثة الملخص، ومنع المستهلك المباشر.
- **`tools/check_registry_taxonomy.py`** يبقى حارس aliases للسجلات الأحادية
  المدرجة في `REGISTRY_FILES`؛ لا يدعي enum enforcement. توسيع enums لكل
  السجلات باقٍ في gap #62 بموعده السلطوي.
- ترحيل MOCK_DEBT من v1 إلى v2 حفظ **635/635** إدخالًا: 235 active و400
  archive، وحلّ IDين مكررين بأسماء تاريخية صريحة. بصمة المصدر محفوظة في
  البيان.
- كلا الحارسين موصولان حاجبين في `.github/workflows/test.yml` ولكل منهما
  اختبارات Rule #59 مستقلة.
- `_ENFORCEMENT.yaml` schema v2 يضيف taxonomy مغلقة
    `gap_priority: [critical, high, medium]` وسياسة SLA ثابتة. أداة
    `migrate_rule_enforcement_v1_to_v2.py` لا تخترع أولوية أو موعداً
    للـlegacy gaps؛ تبقي الترحيل fail-closed حتى المراجعة.
- `UI_ORPHAN_BASELINE.yaml` و`VISUAL_CLAMP_BASELINE.yaml` انتقلا من
     count-only schema v1 إلى exact-identity schema v2 عبر
     `migrate_local_ratchets_v1_to_v2.py`. الـmetric taxonomy مغلقة،
     وlegacy document digest محفوظ، والهجرة تمنع امتصاص finding جديد.
- `GATE_TEST_ROLE_OVERRIDES.yaml` registry جديدة schema v1 بتصنيف مغلق
     `role: [negative, positive, edge, smoke, exemption]`. بوابة Rule #59
     نفسها تتحقق من الـschema والتصنيف وexact pytest node uniqueness
     ووجود العقدة وكونها substantive، وتفشل على أي gate أو node stale.
     إنشاء schema v1 لا يحتاج migration؛ أي تغيير لاحق في التصنيف يحتاج
     schema bump + migration وفق هذه القاعدة.

#### F62 fault class

| F# | الفِئَة | الحارِس |
|---|---|---|
| F62 | Registry taxonomy chaos: free-form categorical values, aliases invisible to aggregate tools, or a registry too large to review. | `check_mock_debt_registry.py` fully for MOCK_DEBT؛ `check_registry_taxonomy.py` for sibling aliases؛ gap #62 remains explicit for universal enum coverage. |

#### السُؤال 55 في الـ checklist

**Registry taxonomy governance** — هَل كُلّ registry YAML لَها `taxonomy:` block في الـ header؟ هَل كُلّ entry's `kind`/`status`/`severity` في الـ declared enum؟ هَل أَيّ free-form `kind:` value تَسَلَّلَ بِدون migration؟

---
