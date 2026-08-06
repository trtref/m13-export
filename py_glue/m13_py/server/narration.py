"""Plain-language narration over the rule-based diagnostic + tuning output.

We deliberately avoid an external LLM here — every sentence is composed
from a curated template library so the narrative stays auditable, runs
offline, and never hallucinates a number that the rules didn't compute.
A future iteration can layer an LLM rewrite on top without changing
this module's API surface.

The narrative has three layers:

  1. **headline**  — one short sentence summing up the diagnosis.
  2. **paragraphs** — per-failure expansions in natural English / Arabic.
  3. **next_steps** — actionable bullets the engineer can copy into a
     run-card or after-action report.

Each section is structured Markdown so the frontend can render it without
extra parsing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class Narrative:
    headline: str
    paragraphs: List[str]
    next_steps: List[str]
    confidence: float          # composite score across cited failures (0..1)
    locale: str = "en"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "headline": self.headline,
            "paragraphs": self.paragraphs,
            "nextSteps": self.next_steps,
            "confidence": self.confidence,
            "locale": self.locale,
        }


# ── Per-failure templates ─────────────────────────────────────────────────
_FAILURE_BLURB: Dict[str, Dict[str, str]] = {
    "underperformance_propulsion": {
        "en": (
            "The motor delivered noticeably less impulse than expected — "
            "the apogee fell short while the burn duration matched, which "
            "almost always points at a thrust-curve scaling miss or a "
            "lower-than-declared propellant mass."
        ),
        "ar": (
            "المحرك أنتج اندفاعاً أقلّ من المتوقَّع — الذروة تراجعت بينما "
            "زمن الاحتراق طابق التوقّع، وهذا غالباً يعني خطأ في معامل منحنى "
            "الدفع أو كتلة وقود أقلّ من المُعلَنة."
        ),
    },
    "underperformance_aero": {
        "en": (
            "The coast phase ended early while the boost matched the "
            "prediction — the vehicle is shedding kinetic energy faster "
            "than the drag table predicts, especially through the M1.0–M1.5 "
            "window."
        ),
        "ar": (
            "مرحلة الانطلاق الحرّ انتهت مبكراً مع تطابُق مرحلة الدفع — "
            "المركبة تفقد طاقة حركية أسرع من توقّعات جدول السحب، خاصة "
            "في نافذة M1.0–M1.5."
        ),
    },
    "pitch_drift_gnc": {
        "en": (
            "The pitch axis oscillated more than nominal during boost. "
            "The autopilot is under-damped — a wind disturbance or a "
            "thrust-misalignment is exciting a mode the gain schedule "
            "doesn't aggressively suppress."
        ),
        "ar": (
            "محور الانحدار اهتزّ أكثر من المتوقَّع خلال الدفع. الطيّار الآلي "
            "غير مكبوح كفاية — اضطراب رياح أو سوء محاذاة الدفع يُثير "
            "وضعاً لا يَكبحه جدول التضبيط بقوة كافية."
        ),
    },
    "q_overshoot": {
        "en": (
            "Peak dynamic pressure exceeded the prediction. Either the "
            "vehicle is lighter than declared (mass-schedule miss) or the "
            "launch elevation was shallower than nominal, both of which "
            "push the speed peak deeper into thicker air."
        ),
        "ar": (
            "الضغط الديناميكي الأقصى تجاوز التوقّع. إمّا أن المركبة أخفّ "
            "من المُعلَن (خطأ كتلة) أو زاوية الإطلاق أقلّ من المعتاد، "
            "وكلاهما يدفع قمّة السرعة عميقاً في هواء أكثف."
        ),
    },
    "premature_burnout": {
        "en": (
            "The motor cut off ahead of schedule. The leading suspects "
            "are propellant load lower than declared, igniter timing, "
            "or a chamber-pressure cut-off that fired early."
        ),
        "ar": (
            "المحرك توقّف قبل الموعد. المرشّحون الرئيسيون: حمولة وقود "
            "أقلّ من المُعلَن، توقيت الشُعِّاع، أو قطع ضغط الغرفة في وقت "
            "أبكر من المُحدَّد."
        ),
    },
    # R9.0.2 — Sensor disagreement (silent IMU bias).
    "sensor_disagreement": {
        "en": (
            "One of the triple-redundant IMUs drifted silently during "
            "boost — the pitch error was monotonically biased in one "
            "direction while roll showed cross-axis contamination. The "
            "voter's mid-value selection let the bias accumulate longer "
            "than it should have. Tightening the cross-validation "
            "threshold forces the voter to isolate the drifting axis "
            "earlier, before the bias propagates into the EKF's "
            "attitude estimate."
        ),
        "ar": (
            "أحد مستشعرات القصور الذاتي الثلاثية انحرف بصمت خلال مرحلة "
            "الدفع — خطأ الانحدار كان مُنحازاً في اتجاه واحد بينما أظهر "
            "الدوران تلوّثاً عَبر المحور. اختيار القيمة المتوسطة في "
            "المصوّت سمح للانحياز بالتراكم أطول مما ينبغي. تضييق عتبة "
            "التصديق المتبادل يُجبر المصوّت على عزل المحور المنحرف "
            "مبكراً، قبل أن ينتشر الانحياز في تقدير وضعية الـ EKF."
        ),
    },
    # R9.0.3 — Actuator saturation.
    "actuator_saturation": {
        "en": (
            "The fins spent too much of the boost phase at or near their "
            "mechanical deflection limit. When the autopilot commands more "
            "correction than the actuators can deliver, the remaining error "
            "goes uncorrected and the vehicle drifts. Reducing the commanded "
            "control-authority limit keeps demands inside the feasible "
            "envelope; adding an allocation bias shifts the neutral point "
            "so the fins have more travel in the direction that matters."
        ),
        "ar": (
            "الزعانف قضت وقتاً مفرطاً من مرحلة الدفع عند حدّها الميكانيكي "
            "الأقصى أو قريباً منه. عندما يطلب الطيّار الآلي تصحيحاً أكبر "
            "ممّا تستطيع المشغّلات تقديمه، يبقى الخطأ المتبقّي بدون تصحيح "
            "وتنحرف المركبة. تقليل حدّ سلطة التحكم المطلوبة يبقي الطلبات "
            "داخل المغلّف الممكن؛ إضافة انحياز توزيع يُزيح النقطة الحيادية "
            "ليتاح للزعانف مسار أكبر في الاتجاه المطلوب."
        ),
    },
    # R9.0.4 — Software fault (non-physical discontinuity).
    "software_fault": {
        "en": (
            "The trajectory shows sudden discontinuities that cannot be "
            "explained by physics — speed jumps exceeding 50 m/s per frame "
            "or non-positive altitude during boost. The most likely causes "
            "are a scheduler deadline miss (the guidance loop overran its "
            "time slice), MPC infeasibility propagating NaN through the "
            "state vector, or a watchdog reset mid-flight. Reducing the "
            "guidance loop rate gives the scheduler more CPU headroom per "
            "tick and is the safest first step."
        ),
        "ar": (
            "المسار يُظهر انقطاعات مفاجئة لا يمكن تفسيرها فيزيائياً — "
            "قفزات سرعة تتجاوز 50 م/ث لكلّ إطار أو ارتفاع غير موجب "
            "خلال مرحلة الدفع. الأسباب الأرجح هي تجاوز موعد المُجدوِل "
            "(حلقة التوجيه تجاوزت شريحتها الزمنية)، أو عدم جدوى MPC "
            "ينشر NaN عبر متجه الحالة، أو إعادة تشغيل المراقب أثناء "
            "الطيران. تقليل معدل حلقة التوجيه يمنح المُجدوِل مساحة "
            "معالجة أكبر لكلّ نبضة وهو الخطوة الأولى الأسلم."
        ),
    },
    # J-R9.0.5 — Air-breathing inlet unstart attribution.
    "air_breathing_unstart": {
        "en": (
            "Cruise-phase thrust collapsed for several consecutive frames "
            "while propellant was still on board — the inlet shock train "
            "detached and the ramjet / scramjet engine unstarted. Recovery "
            "requires either the throttle to back off so the inlet can "
            "re-anchor, or the flight condition (Mach + altitude + AoA) to "
            "drift back into the operating envelope. The corrective levers "
            "are widening the inlet capture-area safety margin and lowering "
            "the envelope warning threshold so the GNC throttles back "
            "before the dropout rather than after."
        ),
        "ar": (
            "انهار الدفع خلال مرحلة الإبحار لعِدّة إطارات متتالية بينما الوقود "
            "لا يزال موجوداً — قطار الصدمة في فُوّهة المدخل انفصل والمحرك "
            "النفّاث (ramjet/scramjet) تعطّل (unstart). الاسترداد يتطلّب إمّا "
            "تخفيض الخانق ليثبت المدخل من جديد، أو تحرّك ظرف الطيران "
            "(Mach + الارتفاع + زاوية الهجوم) إلى داخل ظرف التشغيل. "
            "الإجراءات التصحيحية: توسيع هامش أمان مساحة التقاط الهواء، "
            "وتخفيض عتبة تحذير الظرف لكي يخفّف نظام التوجيه الخانق قبل "
            "حدوث الانهيار بدلاً من بعده."
        ),
    },
    # J-R9.0-NEW — Gimbal slew-rate saturation (mechanical envelope hit).
    "gimbal_stall": {
        "en": (
            "The seeker gimbal hit its slew-rate or acceleration limits "
            "for a sustained period, and lock was lost during a "
            "significant fraction of those moments. The mechanical "
            "envelope cannot follow the target — either the target "
            "maneuvers faster than the gimbal was sized for, or the "
            "gimbal control loop is over-damped. Increase the max slew "
            "rate (+20 % typical step) or lower the damping ratio. If "
            "both are at hardware limits, the target class exceeds this "
            "seeker's tracking envelope and a wider-FOV strap-down "
            "seeker (Spice / Lancet / Switchblade pattern) is the "
            "structural remedy."
        ),
        "ar": (
            "الـ gimbal الَخاصّ بِالـ seeker ضَرَب حُدوده الميكانيكيَّة "
            "(maximum slew rate أَو acceleration) لِفَترَة مُستَدامَة، "
            "وَفَقَد القُفل عَلى الهَدَف خِلال نِسبَة كَبيرَة مِن تِلكَ "
            "اللَحَظات. الإطار الميكانيكيّ لا يَستَطيع مُلاحَقَة الهَدَف "
            "— إمّا أَنَّ الهَدَف يُناوِر أَسرَع مِمّا صُمِّم لَه الـ "
            "gimbal، أَو أَنَّ حَلقَة التَحَكُّم مُفرِطَة التَخميد. زِد "
            "الـ maximum slew rate (خُطوَة تَقليديَّة +20 %) أَو خَفِّض "
            "نِسبَة التَخميد. إذا كانَ كِلاهُما عِندَ الحُدود الـ "
            "hardware، فَإنَّ فِئَة الهَدَف تَتَجاوَز إطار هذا الـ "
            "seeker، وَالعِلاج البِنيَويّ هو الانتِقال إلى seeker "
            "ثابِت ذو حَقل رُؤية أَوسَع (نَمَط Spice / Lancet / "
            "Switchblade)."
        ),
    },
    "dsmac_fix_quality": {
        "en": (
            "The DSMAC scene-matcher reported correlation peaks below "
            "the quality floor on a sustained run during the cruise "
            "phase. When the reference template no longer matches the "
            "live image tightly enough, the missile reverts to INS "
            "dead-reckoning and position error grows linearly with "
            "time. First widen the search window so more INS drift is "
            "absorbed before the matcher gives up; if that does not "
            "help, verify the on-board scene database matches the "
            "actual terrain (seasonal vegetation, recent construction, "
            "dust cover, and night-vs-day reference library mismatches "
            "are common adversaries)."
        ),
        "ar": (
            "أَبلَغَ نِظام DSMAC (مُطابَقَة المَشهَد) عَن قِمَم تَرابُط "
            "أَدنَى مِن الحَدّ الأَدنَى لِلجودَة لِفَترَة مُستَدامَة "
            "خِلال طَور الرَحلَة. عِندَ عَدَم تَطابُق القالَب المَرجِعيّ "
            "مَع الصورَة الحَيَّة بِالشَكل الكافي، يَعود الصاروخ إلى "
            "الاعتِماد عَلى INS وَحده (dead-reckoning) وَيَنمو خَطَأ "
            "المَوقِع خَطّياً مَع الوَقت. أَوَّلاً وَسِّع نافِذَة البَحث "
            "لِيَستَوعِب الـ matcher مَزيداً مِن انحِراف INS قَبل "
            "التَخَلّي. إن لَم يُجدِ، تَحَقَّق مِن مُطابَقَة قاعِدَة "
            "بَيانات المَشاهِد المَخزونَة عَلى مَتن الصاروخ لِلتَضاريس "
            "الحَقيقيَّة (التَغَيُّرات الموسِميَّة، البِناء الجَديد، "
            "الغُبار، وَاختِلاف مَكتَبَة المَراجِع بَين النَهار وَاللَيل "
            "هي الخُصوم المُعتادون)."
        ),
    },
    # J-R9.0-NEW-15 — Thermal protection (TPS / ablation) overload.
    "thermal_overload": {
        "en": (
            "The thermal protection system (TPS — heat shield) was "
            "consumed beyond the safety margin during the run. At "
            "hypersonic or sustained supersonic flight, the "
            "stagnation-point heat flux ablates the TPS material; "
            "once fraction-remaining drops below ~20 % the rocket "
            "has no contingency margin. The corrective action depends "
            "on the current material: if you are already on "
            "carbon-carbon (the strongest), the next lever is "
            "reducing the peak Mach profile so the heat flux integral "
            "over the flight drops. Otherwise, thicken the TPS by "
            "20 % and/or upgrade the material one step up the ladder "
            "(cork → silica-phenolic → pica → carbon-carbon). "
            "Burn-through (fraction_remaining = 0 + burn_through = "
            "true) is a hard fail — the bare structure would be "
            "exposed to hypersonic stagnation heating."
        ),
        "ar": (
            "نِظام الحِمايَة الحَرارِيَّة (TPS — دِرع الحَرارَة) "
            "استُهلِكَ أَبعَد مِن حافَة الأَمان خِلال الرَحلَة. عِندَ "
            "الطَيران فَوق الصَوتيّ أَو الطَيران الأَسرَع مِن الصَوت "
            "لِفَترَة طَويلَة، يَأكُل الـ heat flux في نُقطَة "
            "الإحتِكاك (stagnation point) مادَّة الـ TPS. عِندَما "
            "تَنزِل نِسبَة المُتَبَقّي تَحت ~20 ٪ يَفقُد الصاروخ "
            "هامِش الطَوارِئ. الإجراء التَصحيحيّ يَعتَمِد عَلى "
            "المادَّة الحالِيَّة: إذا كُنتَ بِالفِعل عَلى "
            "carbon-carbon (الأَقوَى)، فالخُطوَة التالِيَة هي "
            "تَخفيض ذُروَة Mach. وَإلا فَزِد سَماكَة الـ TPS "
            "بِنِسبَة 20 ٪ أَو ارفَع المادَّة دَرَجَة عَلى السُلَّم "
            "(cork → silica-phenolic → pica → carbon-carbon). "
            "الاحتِراق الكامِل (burn-through) فَشَل صَلب — الهَيكَل "
            "العاري سَيَتَعَرَّض لِحَرارَة hypersonic stagnation "
            "وَالصاروخ لَن يَنجو."
        ),
    },
    # J-R9.0-NEW-16 — Pre-launch / initial conditions outside safe envelope.
    "launch_conditions": {
        "en": (
            "Pre-launch conditions were outside the safe envelope at the "
            "moment of release / ignition. Wind speed, launch angle, "
            "carrier aircraft speed, or carrier altitude exceeded the "
            "recommended limits for this launch mode. These conditions "
            "may have caused poor separation dynamics, insufficient "
            "initial kinetic energy, or a trajectory that entered a "
            "dangerous flight regime from the start. Review the launch "
            "conditions and retry when the environment is within the "
            "approved envelope."
        ),
        "ar": (
            "ظُروف ما قَبل الإطلاق كانَت خارِج المُغَلَّف الآمِن عِند "
            "لَحظَة التَحرير أَو الاشتِعال. سُرعَة الرياح أَو زاوِيَة "
            "الإطلاق أَو سُرعَة الطائِرَة الحامِلَة أَو ارتِفاعها "
            "تَجاوَزَت الحُدود المُوصى بِها لِهذا النَمَط مِن الإطلاق. "
            "هذه الظُروف قَد تَكون سَبَّبَت ديناميكيّات فَصل سَيِّئَة "
            "أَو طاقَة حَرَكيَّة ابتِدائيَّة غَير كافِيَة أَو مَساراً "
            "دَخَلَ نِظام طَيران خَطير مِن البِداية. راجِع ظُروف "
            "الإطلاق وَأَعِد المُحاوَلَة عِندَما تَكون البيئَة ضِمن "
            "الحُدود المُعتَمَدَة."
        ),
    },
    # J-R9.0-NEW-17 — Structural vibration overload during boost.
    "vibration_overload": {
        "en": (
            "The airframe experienced excessive body-rate vibrations "
            "during the boost phase while dynamic pressure was high "
            "(transonic / max-Q region). This combination is the "
            "structural-resonance signature: the aero loads are "
            "exciting a bending mode that the current airframe "
            "stiffness cannot suppress. Stiffen the structure "
            "(thicker skin, shorter inter-frame spacing, stiffer "
            "joints) to push the first bending-mode frequency above "
            "the excitation band, and reduce fin cant angle to lower "
            "the roll-rate excitation that couples into pitch/yaw "
            "vibration via cross-axis inertia."
        ),
        "ar": (
            "الهيكل تعرَّض لاهتزازات مُفرِطة في معدَّل الدوران "
            "خلال مرحلة الدفع بينما الضغط الديناميكي مرتفع "
            "(المنطقة العابرة للصوت / max-Q). هذا التركيب هو بصمة "
            "الرنين البنيوي: الأحمال الهوائية تُثير وضع انحناء لا "
            "تستطيع صلابة الهيكل الحالية إخماده. قوِّ البنية (جلد "
            "أسمك، مسافات أقصر بين الإطارات، وصلات أصلب) لرفع "
            "تردّد وضع الانحناء الأول فوق نطاق الإثارة، وقلِّل "
            "زاوية ميل الزعانف لتخفيض إثارة معدل الدوران التي "
            "تنتقل إلى اهتزاز الانحدار/الانعراج عبر عزم القصور "
            "المتقاطع."
        ),
    },
    # J-R9.0-NEW-18 — Telemetry communication dropout.
    "comms_dropout": {
        "en": (
            "The telemetry stream shows frozen frames — consecutive "
            "samples where speed and altitude are exactly identical, "
            "indicating the ground station received no new packets and "
            "replayed stale values. This is the classic link-loss "
            "signature. Check the antenna placement (orientation, "
            "ground-plane clearance, cable routing away from the motor), "
            "the telemetry frequency band (900 MHz for range, 2.4 GHz "
            "for bandwidth — not both on the same radio), and RF "
            "shielding around the flight computer. If the dropout "
            "occurred during max-Q, plasma ionisation around the nose "
            "cone may be attenuating the signal — consider a rear-facing "
            "antenna or a relay link via a chase aircraft."
        ),
        "ar": (
            "بث القياس عن بُعد يُظهِر إطارات مُجمَّدة — عَيِّنات "
            "مُتتالية حَيث السرعة والارتفاع مُتطابقان تماماً، ممّا "
            "يُشير إلى أنّ المحطة الأرضية لم تَستقبِل حُزماً جديدة "
            "وأَعادَت تَشغيل قِيَم قديمة. هذه بصمة فقدان الاتصال "
            "الكلاسيكية. تحقَّق من وضع الهوائي (الاتجاه، خلوص المستوي "
            "الأرضي، مسار الكابل بعيداً عن المحرّك)، ونطاق تردد "
            "القياس عن بُعد (900 ميغاهرتز للمدى، 2.4 غيغاهرتز لعرض "
            "النطاق — ليس كلاهما على نفس الراديو)، والتدريع ضد "
            "التردّدات الراديوية حول حاسوب الطيران. إذا حدث الانقطاع "
            "أثناء max-Q، فقد يكون تأيُّن البلازما حول مخروط الأنف "
            "يُضعِف الإشارة — فكِّر في هوائي خلفي أو وصلة ترحيل "
            "عبر طائرة مُرافِقة."
        ),
    },
    # R9.0.1 — Wind disturbance attribution.
    "wind_disturbance": {
        "en": (
            "Boost-phase telemetry carries the signature of a real wind "
            "gust: pitch oscillated rapidly while yaw drifted laterally. "
            "The combination distinguishes this from a mistuned autopilot "
            "(which drifts in one direction without yaw coupling). The "
            "airframe needs more cross-wind compensation, or the inner "
            "loop should anticipate gusts via feedforward rather than "
            "reacting after the fact."
        ),
        "ar": (
            "بيانات مرحلة الدفع تحمل بصمة عَصْفة رياح حقيقية: تذبذُب "
            "سريع للانحدار مع انحراف جانبيّ في الانعراج. هذا التركيب "
            "يُمَيِّزها عن طيّار آليّ سيّء التضبيط (الذي ينحرف باتجاه "
            "واحد بدون اقتران مع الانعراج). البدن يحتاج إلى تعويض رياح "
            "جانبيّ أعلى، أو يجب على الحلقة الداخلية أن تتنبأ بالعَصْفات "
            "عبر التغذية الأمامية بدلاً من ردّ الفعل بعد فوات الأوان."
        ),
    },
}


_VERDICT_BLURB: Dict[str, Dict[str, str]] = {
    "strong_improvement": {
        "en": "The proposed tuning patch is predicted to close the gap to expected by a substantial margin. Apply it and verify on the next live run.",
        "ar": "التضبيط المُقترَح متوقَّع أن يُغلق الفجوة إلى المتوقَّع بهامش كبير. طبّقه وتحقّق منه في الرحلة الحيّة القادمة.",
    },
    "modest_improvement": {
        "en": "The patch should help — predicted gap reduction is modest. Worth applying, but consider raising the safety factor for a stronger step.",
        "ar": "التضبيط يفترض أن يُساعد — تقليل الفجوة متوقَّع متواضع. يَستحق التطبيق، مع التفكير في رفع عامل الأمان لخطوة أقوى.",
    },
    "neutral": {
        "en": "The patch is predicted to be roughly neutral. Try lowering the confidence floor or raising the safety factor before applying.",
        "ar": "التضبيط متوقَّع أن يكون محايداً تقريباً. جرّب تخفيض حدّ الثقة أو رفع عامل الأمان قبل التطبيق.",
    },
    "regression_risk": {
        "en": "Warning: the patch may worsen one or more KPIs. Review the parameter blocklist and rerun before flying with it.",
        "ar": "تحذير: التضبيط قد يُسوّء واحداً أو أكثر من المؤشّرات. راجع قائمة الحجب وأَعِد التشغيل قبل الطيران به.",
    },
    "no_change": {
        "en": "No tuning patch was generated — either no failures cleared the confidence threshold or the rules didn't fire.",
        "ar": "لم يُولَّد تضبيط — إمّا لم يتجاوز أيّ فشل حدّ الثقة، أو القواعد لم تَنفذ.",
    },
}


_ROOT_CAUSE_NAME: Dict[str, Dict[str, str]] = {
    "propulsion": {"en": "propulsion", "ar": "الدفع"},
    "aero":       {"en": "aero",       "ar": "الديناميكا الهوائية"},
    "gnc":        {"en": "GNC",        "ar": "التحكم"},
    "mass":       {"en": "mass schedule", "ar": "جدول الكتلة"},
    "structure":  {"en": "structure",  "ar": "البنية"},
    "wind":       {"en": "wind",       "ar": "الرياح"},
    "sensor":     {"en": "sensor",    "ar": "المستشعر"},
    "actuator":   {"en": "actuator",  "ar": "المشغّل"},
    "launch":     {"en": "launch conditions", "ar": "ظروف الإطلاق"},
    "comms":      {"en": "comms",           "ar": "الاتصالات"},
}


def _format_action(entry: Dict[str, Any], locale: str) -> str:
    direction = "raise" if entry["delta"] > 0 else "lower"
    if locale == "ar":
        verb = "ارفع" if entry["delta"] > 0 else "اخفض"
        return (
            f"{verb} `{entry['paramKey']}` من {entry['before']:.3f} إلى "
            f"{entry['after']:.3f} ({entry['deltaPct']:+.1f}٪) — {entry['rationale']}"
        )
    return (
        f"{direction} `{entry['paramKey']}` from {entry['before']:.3f} to "
        f"{entry['after']:.3f} ({entry['deltaPct']:+.1f}%) — {entry['rationale']}"
    )


def narrate(
    diagnostic: Dict[str, Any],
    patch: Optional[Dict[str, Any]] = None,
    verification: Optional[Dict[str, Any]] = None,
    *,
    locale: str = "en",
) -> Narrative:
    """Compose an English (default) or Arabic narrative.

    Robust to missing patch / verification — used as the hero header on
    the diagnostic page even before the engineer presses "Generate patch".
    """
    failures = diagnostic.get("failures", []) or []
    paragraphs: List[str] = []
    next_steps: List[str] = []
    confidence_acc: float = 0.0

    if not failures:
        if locale == "ar":
            headline = "الرحلة طابقت المسار المتوقَّع داخل التسامحات."
            paragraphs.append(
                "لم تُطلِق أيٌّ من قواعد التشخيص. هذا يعني أنّ المؤشّرات الرئيسية "
                "(الذروة، الذروة الزمنية، السرعة القصوى، الضغط الأقصى، انحراف "
                "الانحدار) كلّها داخل النطاق المسموح."
            )
            next_steps.append(
                "حافظ على هذه المعاملات كـ baseline للرحلات القادمة."
            )
        else:
            headline = "Real flight matched the expected trajectory within tolerances."
            paragraphs.append(
                "None of the diagnostic rules fired. Headline KPIs (apogee, "
                "apogee time, peak speed, max-Q, pitch deviation) are all "
                "inside the allowed envelope."
            )
            next_steps.append(
                "Keep these parameters as the baseline for upcoming runs."
            )
        return Narrative(
            headline=headline,
            paragraphs=paragraphs,
            next_steps=next_steps,
            confidence=1.0,
            locale=locale,
        )

    # Headline: cite the highest-confidence failure + its root cause.
    primary = max(failures, key=lambda f: f.get("confidence", 0.0))
    cause = primary.get("rootCause", "")
    cause_label = _ROOT_CAUSE_NAME.get(cause, {}).get(locale, cause)
    if locale == "ar":
        headline = (
            f"السبب الجذري الأبرز: {cause_label} "
            f"(ثقة {primary.get('confidence', 0) * 100:.0f}٪)."
        )
    else:
        headline = (
            f"Primary root cause: {cause_label} "
            f"({primary.get('confidence', 0) * 100:.0f}% confidence)."
        )

    # Per-failure paragraphs.
    for f in failures:
        code = f.get("code", "")
        blurb = _FAILURE_BLURB.get(code, {}).get(locale)
        if not blurb:
            blurb = f.get("detail", "")
        if locale == "ar":
            prefix = (
                f"**{f.get('title', '')}** — "
                f"الفئة: {_ROOT_CAUSE_NAME.get(f.get('rootCause', ''), {}).get('ar', '')}، "
                f"الثقة {f.get('confidence', 0) * 100:.0f}٪. "
            )
        else:
            prefix = (
                f"**{f.get('title', '')}** — "
                f"category: {_ROOT_CAUSE_NAME.get(f.get('rootCause', ''), {}).get('en', '')}, "
                f"confidence {f.get('confidence', 0) * 100:.0f}%. "
            )
        paragraphs.append(prefix + blurb)
        confidence_acc += f.get("confidence", 0.0)

    # Patch + verification narrative.
    if patch is not None and patch.get("entries"):
        if verification is not None:
            verdict = verification.get("verdict", "neutral")
            blurb = _VERDICT_BLURB.get(verdict, {}).get(locale, "")
            improvement = verification.get("overallImprovementPct", 0.0)
            if locale == "ar":
                paragraphs.append(
                    f"**التحقّق التركيبي**: {blurb} الفجوة الإجمالية تتحرّك "
                    f"من {verification.get('overallGapBeforePct', 0):.1f}٪ إلى "
                    f"{verification.get('overallGapAfterPct', 0):.1f}٪ "
                    f"({improvement:+.1f}٪)."
                )
            else:
                paragraphs.append(
                    f"**Synthetic verification**: {blurb} Overall gap moves "
                    f"from {verification.get('overallGapBeforePct', 0):.1f}% to "
                    f"{verification.get('overallGapAfterPct', 0):.1f}% "
                    f"({improvement:+.1f}%)."
                )

        # Next steps: every patch entry as a verb-phrase.
        for e in patch["entries"][:5]:
            next_steps.append(_format_action(e, locale))
        if len(patch["entries"]) > 5:
            extra = len(patch["entries"]) - 5
            next_steps.append(
                f"+{extra} more parameter change(s) — see patch JSON"
                if locale == "en"
                else f"+{extra} تغيير معامل آخر — راجع ملف الـ JSON"
            )
    else:
        if locale == "ar":
            next_steps.append(
                "ولّد التضبيط من اللوحة أعلاه ثم نزّل الـ JSON المُقترَح."
            )
        else:
            next_steps.append(
                "Generate the tuning patch from the panel above and download the proposed JSON."
            )

    final_confidence = (
        confidence_acc / len(failures) if failures else 0.0
    )

    return Narrative(
        headline=headline,
        paragraphs=paragraphs,
        next_steps=next_steps,
        confidence=final_confidence,
        locale=locale,
    )
