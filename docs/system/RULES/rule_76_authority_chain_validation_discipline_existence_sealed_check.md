> Rule #76 — Authority Chain Validation Discipline (Existence + Sealed Checks at Sign Time)
> Canonical detailed rule for selective loading.
> `AGENTS.md` contains only the compact index and summary.

### Rule #76 — Authority Chain Validation Discipline (Existence + Sealed Checks at Sign Time)

> أُسِّسَت **2026-06-04** بَعد Stage 2 deep inspection (D-MIS-4 + D-MIS-10): كان المسار التاريخي المحذوف `missions.py::lock_simulation_scenario_selection` يَقبَل `algorithms.control_id = "FAKE_CONTROLLER"` + `board_id = "nonexistent"` + `rocket_id = "deleted_rocket"` — وكان الـ server يَفحَص فَقَط أنّ السَلاسِل سَلاسِل (1-64 chars). هذا هو founding incident، وليس وصفاً لمسار إنتاج حيّ. الـ comment كان يُبَرِّر بِأنّ الـ str لَيس enum «لِيَنجو الـ lock مِن backend rename»، لَكِنّ ذلك فَتَح backdoor كامِل: الـ Ed25519 signature صَحيح تَقنياً + الـ burn pipeline يَفشَل لاحِقاً أَو يَبني firmware بِـ default fallback.
>
> Rule #18 + Rule #2 يَفحَصان الـ wizard side. **Rule #76 يَفرِض الفَحص عَلى الـ server side عِندَ كُلّ authority decision**.

#### القاعِدَة في سَطر واحِد

> **«كُلّ authority endpoint في DAL ≥ B (lock، approve، release، deploy، sign) يَقبَل references لِـ entities (rocket_id، board_id، algorithm_id، vehicle_id، mission_id) يَجِب أن يَفحَص قَبل التَوقيع: (1) الـ entity مَوجودَة في الـ catalog/registry، (2) لَو يَتَطَلَّب التَوقيع — الـ entity مُوَقَّعَة هي الأُخرى. الـ string-validation-only (1-64 chars) = blocker. الـ rename/deprecation يُعالَج عَبر `DEPRECATIONS.yaml` (Rule #24)، لا عَبر قَبول كُلّ string.»**

#### الـ 3 شُروط الإلزاميَّة

| الحالَة | السلوك |
|---|---|
| Authority endpoint يَقبَل entity reference | يَفحَص `entity_exists_at_signing_time(id)` ضِدّ الـ catalog/registry؛ يَرفُض 422 مَع `reason: "entity_not_found"` لَو غَير مَوجود |
| Entity مَطلوبَة sealed | فَحص إضافيّ `entity_sealed_at_signing_time(id)` — كُلّ entity لَها criterion sealed مُحَدَّد (algorithm registered، rocket signed، board manifested) |
| Rename / deprecation | الـ legacy IDs مُسَجَّلَة في `DEPRECATIONS.yaml` مَع migration table — الـ verify endpoint يَستَخدِمها |

#### Anti-patterns ✗ / Patterns ✓

```python
# ✗ Anti-pattern (D-MIS-4 founding):
class LockedAlgorithms(_AliasModel):
 control_id: str = Field(..., min_length=1, max_length=64)
 # ← يَقبَل أَيّ string

# ✓ Pattern:
class LockedAlgorithms(_AliasModel):
 control_id: str = Field(..., min_length=1, max_length=64)

 @field_validator("control_id")
 @classmethod
 def _validate_control_id(cls, v: str) -> str:
 from .gnc_registry import is_known_algorithm
 if not is_known_algorithm("control", v):
 raise ValueError(f"control_id '{v}' not in algorithm registry")
 return v
```

#### Pattern Reference (لِلتَقليد)

- **Shared validator module** ✅ `@/home/yoga/FULL/m13/py_glue/m13_py/server/_authority_validators.py` (~280 سَطر، Rule #23 reusability — shared module للـauthority producers الفعّالة أو البديلة مستقبلاً؛ أرشيفا burn/cert-pack لا يستهلكانه كـproducer):
 - `validate_rocket_exists(rocket_id)` — pure filesystem check ضِدّ `_provenance.catalog_root()` (نَفس الـ path الَّذي يَستَخدِمه Rule #67 snapshot)
 - `validate_board_exists(board_id)` — مُماثِل ضِدّ `_provenance.board_root()`
 - `validate_algorithm_exists(kind, algorithm_id)` — لـ kind ∈ {control, guidance, nav, allocation}، يَستَخدِم `gnc_factories.list_*_backends()` inventory helpers (هي frozenset mirrors لِلـ `_*_TABLE` dispatch tables — كُلّ id مَقبول هُنا يُعَلَم أنّ الـ runner يَستَطيع instantiate-ه)
 - `resolve_deprecated_alias(kind, id)` — DEPRECATIONS.yaml lookup لِـ Rule #24 lane (الـ pattern جاهِز لِأَوَّل algorithm rename)
 - 3 typed exceptions: `RocketNotFoundError`, `BoardNotFoundError`, `AlgorithmNotFoundError` — كُلُّها `ValueError` subclasses (Pydantic-friendly)

- **Release authority boundary** ✅ `@/home/yoga/FULL/m13/py_glue/m13_py/server/flight_packages.py::create_flight_release_candidate` — لا ينشئ release draft إلا من `FlightGncPackage` موثوقة وموقعة و`BoardEventBindingPackage` موقعة، ثم يثبت تطابق GNC id/hash وfirmware hash وhardware hash وهوية board.

- **Board-event compilation boundary** ✅ `@/home/yoga/FULL/m13/py_glue/m13_py/server/board_event_bindings.py::compile_board_event_binding` — يرفض endpoint غير الموجود أو المعاد استخدامه، role غير الموافق لنوع الحدث، والـlogical capability الناقصة أو الزائدة قبل إنشاء الحزمة.

- **gnc_factories inventory helpers** ✅ `@/home/yoga/FULL/m13/py_glue/m13_py/server/gnc_factories.py::list_{nav,guidance,control,allocation}_backends()` — frozenset mirrors لِلـ dispatch tables. الـ nav helper pinned لِـ `RUNNABLE_NAVIGATION_BACKENDS` SSOT (Rule #16) فَلا يُمكِن drift بَين «registered» و «buildable».

- **Test contract** ✅ `@/home/yoga/FULL/m13/py_glue/tests/test_flight_packages.py` يثبت التوقيع والثقة وتطابق GNC/JBEB/firmware/hardware عند الإصدار، و`@/home/yoga/FULL/m13/py_glue/tests/test_board_event_bindings.py` يثبت وجود endpoints وصحة roles واكتمال capabilities ومقاومة التلاعب، و`@/home/yoga/FULL/m13/py_glue/tests/test_flight_event_plans.py` يرفض حقول السلطة المتقاعدة وschema v2 المحتواة.

#### Scope + Enforcement (الحالَة 2026-08-06)

تَنطَبِق على كُلّ endpoint فعّال يَأخُذ entity ID + يَتَوَقَّع signature. مسار mission lock المؤسس للقاعدة محذوف، ولا تنطبق كمسار إنتاج على tombstones/archive في `burn.py` و`cert_pack.py`.

| Surface | Status | Session |
|---|---|---|
| `flight_packages.py::create_flight_release_candidate` | ✅ closed | signed/trusted GNC + signed JBEB + cross-hash/board checks في `test_flight_packages.py` |
| `board_event_bindings.py::compile_board_event_binding` | ✅ closed | endpoint/role/capability validation في `test_board_event_bindings.py` |
| `_authority_validators.py` shared module | ✅ closed | J-R7.RULE76.MISSIONS — Rule #23 reusability promotion من البِدايَة |
| `gnc_factories.list_*_backends()` inventory helpers | ✅ closed | J-R7.RULE76.MISSIONS — 4 helpers، pinned لِلـ dispatch tables |
| `missions.py::verify_simulation_scenario_chain` | design-only | يتحقق من سلسلة التصميم فقط ولا يمنح release/flight authority |
| Historical burn sign/build/upload | contained | Producer removed; body-free tombstones reject every forward action. A replacement must register here only when an active contract exists. |
| Historical cert-pack generate/release | contained | Archive reads remain fail-loud; generation is a body-free tombstone and no release authority is claimed. |
| **`tools/check_authority_validation.py` CI gate** | ⏳ open | **J-PIPELINE.RULE76.GATE** (~3h) — يَفحَص أنّ كُلّ authority endpoint في scope يَستَدعي الـ 3 validators (rocket + board + toolchain) |

**عقد لأي producer بديل مستقبلي**: مسار build/sign الفعّال يَفحَص أَنّ الـ `toolchain_id` (e.g. `arm-none-eabi-gcc-12.2.1+sha256:abc...`) في `docs/system/TOOLCHAIN_ALLOW_LIST.yaml` مع fingerprint وcanonical flags. لا يُفعّل هذا العقد tombstones التاريخية؛ يُسجّل التنفيذ والاختبارات هنا فقط عند إضافة producer جديد فعلياً.

**الإغلاق الحيّ الحالي**:
- `_verify_signed_gnc_integrity()` يعيد حساب seal قبل استهلاك تصميم GNC المخزن.
- `create_flight_release_candidate()` يتحقق من التوقيع والثقة ومن تطابق GNC/JBEB/firmware/hardware/board.
- `compile_board_event_binding()` يتحقق من endpoint/role/capability قبل إنشاء JBEB، و`verify_board_event_binding_record()` يتحقق من hash والتوقيع.
- `test_flight_packages.py` + `test_board_event_bindings.py` + `test_flight_event_plans.py` تغطي عقد السلطة الحي ورفض حقول FlightExecutionPackage v2 المتقاعدة.

#### F76 fault class (closure-confirmed)

| F# | الفِئَة | الحارِس |
|---|---|---|
| F76 | Unvalidated authority reference (authority endpoint يَقبَل string entity ID بِلا فَحص وُجود/seal → قد يوقّع على entity وهمية ثم يفشل المسار لاحقاً أو يستهلك fallback غير موثق — D-MIS-4 + D-MIS-10 founding instance) | Rule #76 عبر `flight_packages.py::create_flight_release_candidate` و`board_event_bindings.py::compile_board_event_binding` و`_verify_signed_gnc_integrity`، مع اختبارات `test_flight_packages.py` و`test_board_event_bindings.py` و`test_flight_event_plans.py` التي تفحص الوجود والتوقيع والثقة والـcross-hash والـendpoint role/capability ورفض حقول السلطة المتقاعدة. |

**السُؤال 68 — Authority chain validation**: هَل كُلّ authority endpoint يَفحَص أنّ entity references مَوجودَة في الـ catalog/registry وقت التَوقيع؟ هَل أَيّ endpoint يَكتَفي بِـ string validation (length-only) فَقَط؟ هَل الـ legacy IDs مُسَجَّلَة في `DEPRECATIONS.yaml` بِـ `kind: algorithm` + `target: <kind>:<old_id>` + `replacement: <new_id>` لِلـ aliases؟ هَل الـ HTTP 422 envelope يَحوي `field` + `invalid_value` + (لِلـ algorithms) `kind`، فَالـ UI تَستَطيع render actionable error بِدون parsing free-text؟ السُؤال الحاسِم: «لَو الـ operator يَكتُب `control_id = "FAKE_CONTROLLER_THAT_DOES_NOT_EXIST"` في الـ lock request، هَل النِظام يُسَجِّل التَوقيع أَم يَرفُض بِـ 422 يَدُلّ على الـ field المَعيب؟»

---
