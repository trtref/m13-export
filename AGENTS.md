# AGENTS

# AGENTS.md — JIHAD Project Ground Truth

> هذا المَلَفّ **فهرس**. القَواعِد التَفصيليَّة كامِلَة في `docs/system/RULES/`.
الفهرس يُحمَّل في كُلّ جَلسة، والـdetails تُحمَّل حسب السياق.
حالة المَشروع النشطة في `PENDING_PLAN.md`؛ تاريخ الإغلاق المفهرس في
`docs/system/SESSION_ARCHIVE/INDEX.md`. تحقّق أيضاً من حالة Git عند الشك.
>

<!-- SESSION_CLOSURE_TARGET: PENDING_PLAN.md -->

> **عقد دائم:** `PENDING_PLAN.md` للحالة النشطة وسجل الإغلاق الحالي المختصر
> فقط (حد 10 KiB وسجل واحد). قبل إغلاق الجلسة التالية يُرحّل السجل السابق
> إلى `docs/system/SESSION_ARCHIVE/` بأداة Rule #11. لا تُكتب سجلات جلسات
> في `AGENTS.md` أو `docs/system/RULES/`؛ هذه الملفات للسياسة فقط.

---

## 0. كيف تَعمَل مَع القَواعِد (آليَّة التَحميل الذَكيّ)

**قَواعِد التَشغيل**:

1. اقرَأ هذا الفهرس كامِلاً (هو ما تَراه الآن) — يَكفي لِلـ awareness.
2. قَبل لَمس مِنطَقَة مُعَيَّنَة، شَغِّل:

    ```bash
    python3 tools/rules_for_paths.py <path1> [<path2> ...]
    ```

    يُعيد قائِمَة مَلَفّات القَواعِد ذات الصِلَة. اقرَأها قَبل الشُروع.

3. الـ always-load rules (#11، #13، #15، #20، #120) تَظهَر دائِماً في النَتيجَة.
4. عِندَ الشَكّ، اقرَأ القاعِدَة كامِلَة مِن `docs/system/RULES/rule_NN_*.md`.

**عِندَ تَأسيس قاعِدَة جَديدَة**:

1. أَنشِئ المَلَفّ السلطويّ `docs/system/RULES/rule_NN_*.md` وفيه النِطاق
   والإنفاذ والبوابة الآلية؛ ما لا يُفحَص آلياً يُوسَم إرشاداً.
2. شَغِّل `python3 tools/build_rules_index.py` واستَبدِل فهرس §1 بالمُخرَج
   المُختَصَر فقط.
3. حَدِّث `docs/system/RULES/_MANIFEST.txt` و
   `docs/system/RULES/_CONTEXT_MAP.yaml` حسب النِطاق، وصَنِّف رقم القاعدة
   مرة واحدة في `docs/system/RULES/_PRINCIPLES.yaml` ومرة واحدة في
   `docs/system/RULES/_ENFORCEMENT.yaml`.
4. لا تُضِف تفاصيل أو checklist أو أمثلة إلى `AGENTS.md`.

**الـ always rules** (تَنطَبِق عَلى كُلّ مَهمَّة بِغَضّ النَظَر عَن الـ path):

- **#11** Session Closure · **#13** Fail-Loud · **#15** Root-Cause · **#20** Determinism · **#120** Replacement Closure

---

## 1. User Rules — سبعة مبادئ تنظيميّة، والقواعد كاملة بلا إلغاء

> المبادئ السبعة طبقة تنظيم فقط. لا تستبدل قاعدة، ولا تغيّر إنفاذها أو
> تحميلها. النص السلطوي في `docs/system/RULES/rule_NN_*.md`، وسلطة التحميل
> حسب المسار تبقى `docs/system/RULES/_CONTEXT_MAP.yaml`.
>

**خريطة التصنيف**: `docs/system/RULES/_PRINCIPLES.yaml` — كل قاعدة من
`_MANIFEST.txt` تظهر مرة واحدة تحت مبدأ أساسي، وعلاقاتها المتقاطعة تبقى
داخل ملفها.

**حقيقة الإنفاذ**: `docs/system/RULES/_ENFORCEMENT.yaml` تصنّف كل قاعدة
مرة واحدة:

- `enforced`: بوابة موجودة، حاجبة في CI، ولها خمسة اختبارات على الأقل.
- `gap`: قابلة للفحص آلياً لكن بوابتها غائبة أو غير مكتملة؛ لا تُدّعى
  ملزمة، وتخضع لساعة إغلاق صلبة حسب الأولوية في `_ENFORCEMENT.yaml`.
- `guidance`: حكم هندسي بشري أو قاعدة متقاعدة؛ إرشاد لا إنفاذ إلزامي.

يفحص السجل `python3 tools/check_rule_enforcement_registry.py --check`، ولا
يشارك في تحميل القواعد؛ تبقى `_CONTEXT_MAP.yaml` سلطة التحميل الوحيدة.

**توليد آليّ**: هَذا الفهرس مُوَلَّد بِـ
`python3 tools/build_rules_index.py --write` ويُفحَص بِـ
`python3 tools/check_rule_principle_coverage.py --check`.

<!-- BEGIN AUTO-GENERATED RULES INDEX -->

### Principle P1 — الحقيقة والسلطة وقابلية التتبّع / Truth, Authority, and Provenance

> يحمي مصدر الحقيقة وهوية المدخلات والمخرجات وسلسلة السلطة والأثر القابل لإعادة الإنتاج.

- **Rule #3 — Backend = Single Source of Truth (DAL ≥ B)** · `docs/system/RULES/rule_03_backend_single_source_of_truth_dal_b.md`
- **Rule #34 — Approximation Fidelity Contract (Design-Time Estimate ≠ Runtime Truth)** · `docs/system/RULES/rule_34_approximation_fidelity_contract_design_time_estimate_runtime.md`
- **Rule #35 — Domain-Named Identifiers (Reference = Citation, not Identity)** · `docs/system/RULES/rule_35_domain_named_identifiers_reference_citation_not_identity.md`
- **Rule #36 — Output Provenance (صِدق المُخرَجات المعروضة — DAL D included)** · `docs/system/RULES/rule_36_output_provenance_صدق_المخرجات_المعروضة_dal_d_included.md`
- **Rule #37 — Input-Derived Physics (No Hardcoded Stand-ins for Computed Quantities)** · `docs/system/RULES/rule_37_input_derived_physics_no_hardcoded_stand_ins_for_computed_qu.md`
- **Rule #51 — Physical KPI Truth-vs-Derivation (DAL ≥ B Sign-Off KPIs)** · `docs/system/RULES/rule_51_physical_kpi_truth_vs_derivation_dal_b_sign_off_kpis.md`
- **Rule #54 — KPI Industry-Standard Formula (Name = Definition)** · `docs/system/RULES/rule_54_kpi_industry_standard_formula_name_definition.md`
- **Rule #66 — Durable Evidence Discipline (Audit / Sign-off / Approval Records Survive Restart)** · `docs/system/RULES/rule_66_durable_evidence_discipline_audit_sign_off_approval_records.md`
- **Rule #67 — Artifact Provenance Discipline (Sign-Off Hash Covers Every Reproducibility Input)** · `docs/system/RULES/rule_67_artifact_provenance_discipline_sign_off_hash_covers_every_re.md`
- **Rule #68 — Source-of-Truth Integrity Discipline (Catalog / Library / Reference Data Tamper Detection)** · `docs/system/RULES/rule_68_source_of_truth_integrity_discipline_catalog_library_referen.md`
- **Rule #72 — Approximation Regime Coverage Discipline (Hardcoded Design Literals Declared with Regime + Escape)** · `docs/system/RULES/rule_72_approximation_regime_coverage_discipline_hardcoded_design_li.md`
- **Rule #73 — Run-Result Identity Binding Discipline (Result Provenance + Display Atomicity)** · `docs/system/RULES/rule_73_run_result_identity_binding_discipline_result_provenance_dis.md`
- **Rule #75 — القاعدة** · `docs/system/RULES/rule_75_cross_stage_pin_discipline_multi_wizard_signed_dependency_ch.md`
- **Rule #76 — Authority Chain Validation Discipline (Existence + Sealed Checks at Sign Time)** · `docs/system/RULES/rule_76_authority_chain_validation_discipline_existence_sealed_check.md`
- **Rule #78 — Hash Stability Under Schema Evolution Discipline** · `docs/system/RULES/rule_78_hash_stability_under_schema_evolution_discipline.md`
- **Rule #80 — Run-Source Vehicle Provenance (Signed-Vehicle Backing for Every Run)** · `docs/system/RULES/rule_80_run_source_vehicle_provenance_signed_vehicle_backing_for_eve.md`
- **Rule #89 — Vehicle Identity Continuity Discipline (Run ↔ Display Identity Match)** · `docs/system/RULES/rule_89_vehicle_identity_continuity_discipline_run_display_identity.md`
- **Rule #90 — Origin-Stamp Integrity Discipline (KPI Source-Tag ↔ Value Coherence)** · `docs/system/RULES/rule_90_origin_stamp_integrity_discipline_kpi_source_tag_value_coher.md`
- **Rule #92 — Runtime Catalog Integrity Discipline (Sandbox-Run Catalog Trust)** · `docs/system/RULES/rule_92_runtime_catalog_integrity_discipline_sandbox_run_catalog_tru.md`
- **Rule #102 — Meaning-Contract Discipline (Semantic Role ↔ Engineering Claim Agreement)** · `docs/system/RULES/rule_102_meaning_contract_discipline_semantic_role_engineering_claim.md`
- **Rule #108 — Physical-Truth Single-Source Discipline (Cross-Subsystem Model Consistency)** · `docs/system/RULES/rule_108_physical_truth_single_source_discipline_cross_subsystem_mode.md`
- **Rule #110 — Evaluation–Execution Causal Separation** · `docs/system/RULES/rule_110_evaluationexecution_causal_separation.md`
- **Rule #112 — Simulation-Oracle Isolation Discipline (Plant Truth Must Not Cross Into Flight)** · `docs/system/RULES/rule_112_simulation_oracle_isolation_discipline_plant_truth_must_not.md`
- **Rule #117 — Catalog Fork Physical Identity (هويّة فيزياء الـfork غير المعدّل)** · `docs/system/RULES/rule_117_catalog_fork_physical_identity_هوية_فيزياء_الـfork_غير_المعد.md`

### Principle P2 — الاكتمال الرأسي والوصول التشغيلي / End-to-End Reachability and Wiring

> يضمن أن كل قدرة وبيان يعبران الطبقات والأسلاك ويصلان إلى المستهلك التشغيلي الفعلي.

- **Rule #1 — Backend-First Discipline** · `docs/system/RULES/rule_01_backend_first_discipline.md`
- **Rule #4 — Full-Stack Honesty (8 طَبَقات)** · `docs/system/RULES/rule_04_full_stack_honesty_8_طبقات.md`
- **Rule #5 — Vertical Slice Discipline (Mission Journey)** · `docs/system/RULES/rule_05_vertical_slice_discipline_mission_journey.md`
- **Rule #9 — Cross-Store / Cross-Service Wiring Test** · `docs/system/RULES/rule_09_cross_store_cross_service_wiring_test.md`
- **Rule #10 — Consumer-Reach Discipline (No Orphan Backends)** · `docs/system/RULES/rule_10_consumer_reach_discipline_no_orphan_backends.md`
- **Rule #14 — Cross-Language Schema Parity** · `docs/system/RULES/rule_14_cross_language_schema_parity.md`
- **Rule #16 — Runtime Reachability Invariant (UI option ↔ hot path consumer)** · `docs/system/RULES/rule_16_runtime_reachability_invariant_ui_option_hot_path_consumer.md`
- **Rule #41 — Operator-Commanded Quantity Handoff Continuity (Physical OR UX-State)** · `docs/system/RULES/rule_41_operator_commanded_quantity_handoff_continuity_physical_or_u.md`
- **Rule #52 — Enum Cross-Language Codegen (C++ ↔ TS/Python Mirror)** · `docs/system/RULES/rule_52_enum_cross_language_codegen_c_tspython_mirror.md`
- **Rule #53 — Cross-Protocol Response Parity (REST ↔ WS ↔ SSE)** · `docs/system/RULES/rule_53_cross_protocol_response_parity_rest_ws_sse.md`
- **Rule #55 — Wire-Helper Field Completeness (Interface → Payload Helper)** · `docs/system/RULES/rule_55_wire_helper_field_completeness_interface_payload_helper.md`
- **Rule #64 — Cross-Language Parity Universal (Beyond TS↔Python)** · `docs/system/RULES/rule_64_cross_language_parity_universal_beyond_tspython.md`
- **Rule #84 — Endpoint Dispatch Consistency (Pre-Flight vs Runtime Agreement)** · `docs/system/RULES/rule_84_endpoint_dispatch_consistency_pre_flight_vs_runtime_agreemen.md`
- **Rule #87 — القاعدة** · `docs/system/RULES/rule_87_pipeline_end_to_end_chain_integrity_لا_flight_binary_بدون_سل.md`
- **Rule #96 — Payload Delivery Completeness Discipline** · `docs/system/RULES/rule_96_payload_delivery_completeness_discipline_server_tuning_board.md`
- **Rule #98 — Catalog Field Reach Discipline (الـ layered defense لِكُلّ catalog field)** · `docs/system/RULES/rule_98_catalog_field_reach_discipline_الـ_layered_defense_لكل_catal.md`
- **Rule #99 — Input Influence Verification (الـ deep rule — الـ behavioral guarantee)** · `docs/system/RULES/rule_99_input_influence_verification_الـ_deep_rule_الـ_behavioral_gu.md`
- **Rule #100 — Sim Path Convergence Discipline (الـ structural root cause الـ architectural)** · `docs/system/RULES/rule_100_sim_path_convergence_discipline_الـ_structural_root_cause_ال.md`
- **Rule #101 — Qualified-Package Execution Equivalence** · `docs/system/RULES/rule_101_sim_success_implies_flight_config_ssf_pipeline_behavioral_eq.md`
- **Rule #111 — Accepted-Domain Consumption Discipline (No Accepted Dead Data)** · `docs/system/RULES/rule_111_accepted_domain_consumption_discipline_no_accepted_dead_data.md`

### Principle P3 — السلامة الفيزيائية والفشل الصريح / Safety, Physical Validity, and Fail-Loud

> يرفض الحالات غير الآمنة أو غير الفيزيائية ويجعل كل فشل مرئياً ومحدداً وقابلاً للتشخيص.

- **Rule #2 — Hardware-First for Flight Code** · `docs/system/RULES/rule_02_hardware_first_for_flight_code.md`
- **Rule #12 — Adversarial Input Hardening (DAL ≥ B)** · `docs/system/RULES/rule_12_adversarial_input_hardening_dal_b.md`
- **Rule #13 — Fail-Loud Discipline (DAL ≥ B)** · `docs/system/RULES/rule_13_fail_loud_discipline_dal_b.md`
- **Rule #18 — Physics-Architecture Coupling (Vehicle ↔ Controller compatibility)** · `docs/system/RULES/rule_18_physics_architecture_coupling_vehicle_controller_compatibili.md`
- **Rule #27 — Defensive Branching Discipline (DAL ≥ B Flow Control)** · `docs/system/RULES/rule_27_defensive_branching_discipline_dal_b_flow_control.md`
- **Rule #32 — Physical Envelope Validation (Domain Range Discipline)** · `docs/system/RULES/rule_32_physical_envelope_validation_domain_range_discipline.md`
- **Rule #39 — Initialization Discipline (تَهيئة المُتَغَيِّرات قَبل الاستِعمال — JSF-AV §4.16)** · `docs/system/RULES/rule_39_initialization_discipline_تهيئة_المتغيرات_قبل_الاستعمال_jsf.md`
- **Rule #40 — Expression Order & Side-Effects Discipline (ترتيب التقييم والآثار الجانبيّة — JSF-AV §4.28)** · `docs/system/RULES/rule_40_expression_order_side_effects_discipline_ترتيب_التقييم_والآث.md`
- **Rule #42 — Forbidden Standard Library in DAL ≥ B (JSF-AV §4.5.1 AV 16-25)** · `docs/system/RULES/rule_42_forbidden_standard_library_in_dal_b_jsf_av_451_av_16_25.md`
- **Rule #44 — No Unreachable / Useless Code (JSF-AV §4.24 AV 186-187)** · `docs/system/RULES/rule_44_no_unreachable_useless_code_jsf_av_424_av_186_187.md`
- **Rule #46 — Scheduled Gains Discipline** · `docs/system/RULES/rule_46_scheduled_gains_discipline.md`
- **Rule #57 — Frontend Helper Adversarial (Projection / Statistics / Sampling)** · `docs/system/RULES/rule_57_frontend_helper_adversarial_projection_statistics_sampling.md`
- **Rule #74 — Cross-Field Invariant Discipline (Pairwise / N-ary Physical Consistency)** · `docs/system/RULES/rule_74_cross_field_invariant_discipline_pairwise_n_ary_physical_con.md`
- **Rule #93 — Comment-Constraint Semantic Match Discipline (Math Symbol ↔ Operator Strictness Agreement)** · `docs/system/RULES/rule_93_comment_constraint_semantic_match_discipline_math_symbol_ope.md`
- **Rule #104 — Catalog Controller = PID Discipline (Three-Loop Retained, Not Catalog-Default)** · `docs/system/RULES/rule_104_catalog_controller_pid_discipline_three_loop_retained_not_ca.md`
- **Rule #105 — Physics-First Diagnostic Discipline (Understand Before Tuning)** · `docs/system/RULES/rule_105_physics_first_diagnostic_discipline_understand_before_tuning.md`

### Principle P4 — الحتمية والسلامة العددية والزمنية / Determinism, Numerical, and Temporal Integrity

> يحفظ قابلية التكرار وصحة الحساب والحدود الزمنية والأحداث والموارد عبر المنصات.

- **Rule #20 — Determinism Discipline (Reliability for DAL ≥ B)** · `docs/system/RULES/rule_20_determinism_discipline_reliability_for_dal_b.md`
- **Rule #21 — Portability Discipline (DAL ≥ B + Wire Formats)** · `docs/system/RULES/rule_21_portability_discipline_dal_b_wire_formats.md`
- **Rule #26 — Real-Time Bounded Execution (Hot Path Temporal Determinism)** · `docs/system/RULES/rule_26_real_time_bounded_execution_hot_path_temporal_determinism.md`
- **Rule #43 — Integer Operator Safety (JSF-AV §4.21 AV 162-167)** · `docs/system/RULES/rule_43_integer_operator_safety_jsf_av_421_av_162_167.md`
- **Rule #91 — Multi-Stage Event Preservation Discipline (Downsampler ↔ Stage Transition Coverage)** · `docs/system/RULES/rule_91_multi_stage_event_preservation_discipline_downsampler_stage.md`
- **Rule #109 — Approximation-Budget Validation Discipline (Declared Budget Must Be Measured, Not Claimed)** · `docs/system/RULES/rule_109_approximation_budget_validation_discipline_declared_budget_m.md`
- **Rule #116 — Intra-Step Event Boundary Semantics (دلالة حدود الأحداث داخل خطوة التكامل)** · `docs/system/RULES/rule_116_intra_step_event_boundary_semantics_دلالة_حدود_الأحداث_داخل.md`
- **Rule #118 — Static Resource Budget Discipline (Flash / RAM / CPU Per-Board + WCET Measured, Not Claimed)** · `docs/system/RULES/rule_118_static_resource_budget_discipline_flash_ram_cpu_wcet_per_board.md`
- **Rule #119 — Dimensional & Frame Safety Gate (Units/Frames Verified Across Wires, Not Just Documented)** · `docs/system/RULES/rule_119_dimensional_frame_safety_gate_units_frames_verified_across_wires.md`

### Principle P5 — العقود المعمارية وقابلية التطور / Architecture, Contracts, and Evolvability

> يحافظ على بنية قابلة للصيانة والتوسعة بعقود وأنواع وانتقالات حالة متماسكة.

- **Rule #6 — Source-Set Classification (flight vs design)** · `docs/system/RULES/rule_06_source_set_classification_flight_vs_design.md`
- **Rule #8 — Target Profile Explicitness (mcu / linux / accelerated)** · `docs/system/RULES/rule_08_target_profile_explicitness_mcu_linux_accelerated.md`
- **Rule #22 — Maintainability Discipline (Human-Temporal Portability)** · `docs/system/RULES/rule_22_maintainability_discipline_human_temporal_portability.md`
- **Rule #23 — Reusability Discipline (Shared-Helper-First)** · `docs/system/RULES/rule_23_reusability_discipline_shared_helper_first.md`
- **Rule #24 — Extensibility Discipline (Open-Closed Principle + Plugin-First)** · `docs/system/RULES/rule_24_extensibility_discipline_open_closed_principle_plugin_first.md`
- **Rule #25 — Self-Documenting Code (Readability في عُمق المُحتَوى)** · `docs/system/RULES/rule_25_self_documenting_code_readability_في_عمق_المحتوى.md`
- **Rule #28 — Type Safety & Cast Discipline (DAL ≥ B Type Hygiene)** · `docs/system/RULES/rule_28_type_safety_cast_discipline_dal_b_type_hygiene.md`
- **Rule #30 — Interface Contract Testing (Liskov Discipline، JSF-AV §5)** · `docs/system/RULES/rule_30_interface_contract_testing_liskov_discipline_jsf_av_5.md`
- **Rule #45 — Encapsulated Global Data (JSF-AV §4.26 AV 207)** · `docs/system/RULES/rule_45_encapsulated_global_data_jsf_av_426_av_207.md`
- **Rule #62 — Registry Taxonomy Governance (No Free-Form `kind:` Values)** · `docs/system/RULES/rule_62_registry_taxonomy_governance_no_free_form_kind_values.md`
- **Rule #70 — Workflow Atomicity Discipline (Side-Effect Actions Wait for Pending Mutations)** · `docs/system/RULES/rule_70_workflow_atomicity_discipline_side_effect_actions_wait_for_p.md`
- **Rule #71 — Mutation Concurrency Discipline (Optimistic Concurrency on Every State Mutation)** · `docs/system/RULES/rule_71_mutation_concurrency_discipline_optimistic_concurrency_on_ev.md`
- **Rule #77 — Cross-Tab Coherence Discipline (Multi-Tab State Consistency)** · `docs/system/RULES/rule_77_cross_tab_coherence_discipline_multi_tab_state_consistency.md`
- **Rule #79 — Opaque Field Discipline (Typed Schema for Dict[str, Any] Fields)** · `docs/system/RULES/rule_79_opaque_field_discipline_typed_schema_for_dictstr_any_fields.md`
- **Rule #81 — Debounced-Flush Drainage Discipline (Race-Free Side-Effects on Queued Writes)** · `docs/system/RULES/rule_81_debounced_flush_drainage_discipline_race_free_side_effects_o.md`
- **Rule #86 — Composer Child-Set Semantic Closure (Intra-Module Runnable Agreement)** · `docs/system/RULES/rule_86_composer_child_set_semantic_closure_intra_module_runnable_ag.md`
- **Rule #115 — Discriminator–Payload Transition Closure (إغلاق انتقال النوع وحمولته)** · `docs/system/RULES/rule_115_discriminatorpayload_transition_closure_إغلاق_انتقال_النوع_و.md`
- **Rule #120 — Replacement Closure Discipline (Replace Means Remove the Old Path)** · `docs/system/RULES/rule_120_replacement_closure_discipline_replace_means_remove_old_path.md`

### Principle P6 — صدق واجهة المشغّل والدلالة / Operator Truth, Semantics, and Decision Support

> يضمن أن ما يراه المشغّل ويختاره يحمل المعنى والمصدر والتمثيل الصحيح عند موضع القرار.

- **Rule #47 — UI Exposure Discipline (Backend Param Audience Taxonomy + Rule #16 Backward)** · `docs/system/RULES/rule_47_ui_exposure_discipline_backend_param_audience_taxonomy_rule.md`
- **Rule #49 — UI Surface Reach (Function-Level Converse of Rule #16)** · `docs/system/RULES/rule_49_ui_surface_reach_function_level_converse_of_rule_16.md`
- **Rule #50 — Workflow Gate Content-Awareness (DAL ≥ B — Sign-off / Lock / Release)** · `docs/system/RULES/rule_50_workflow_gate_content_awareness_dal_b_sign_off_lock_release.md`
- **Rule #56 — Label Semantic Conditional (Display ≠ Static)** · `docs/system/RULES/rule_56_label_semantic_conditional_display_static.md`
- **Rule #63 — DAL D Coverage Extension (Operator-Facing Surfaces Are Critical Too)** · `docs/system/RULES/rule_63_dal_d_coverage_extension_operator_facing_surfaces_are_critic.md`
- **Rule #82 — Completion-Ratio Transparency Discipline (Wizard Sign-Off Authoring Coverage)** · `docs/system/RULES/rule_82_completion_ratio_transparency_discipline_wizard_sign_off_aut.md`
- **Rule #83 — Semantic Audience Audit Discipline (Operator-Tagged = Execution Consumer)** · `docs/system/RULES/rule_83_semantic_audience_audit_discipline_operator_tagged_execution.md`
- **Rule #85 — Visual-Physics Identity Coupling (UI Mesh ↔ In-Browser Sim Vehicle Identity)** · `docs/system/RULES/rule_85_visual_physics_identity_coupling_ui_mesh_in_browser_sim_vehi.md`
- **Rule #88 — Disclosure Proximity Discipline (Source label لا يَنفَصِل عَن الـ value)** · `docs/system/RULES/rule_88_disclosure_proximity_discipline_source_label_لا_ينفصل_عن_الـ.md`
- **Rule #94 — Operator Decision-Support Discipline (Usability — ISO 25010 §Usability + ISO 9241-110)** · `docs/system/RULES/rule_94_operator_decision_support_discipline_usability_iso_25010_usa.md`
- **Rule #103 — Mode-Invariant Domain Surface Discipline** · `docs/system/RULES/rule_103_mode_invariant_domain_surface_discipline.md`
- **Rule #106 — Decision-Support Affordance Co-location Discipline** · `docs/system/RULES/rule_106_decision_support_affordance_co_location_discipline.md`
- **Rule #113 — Catalog-to-UI Semantic Reach Discipline** · `docs/system/RULES/rule_113_catalog_to_ui_semantic_reach_discipline.md`
- **Rule #114 — Representation-Fidelity Discipline (Perceptual Adequacy — الشكل يفرض التمثيل)** · `docs/system/RULES/rule_114_representation_fidelity_discipline_perceptual_adequacy_الشكل.md`

### Principle P7 — التحقق والأدلة وحوكمة القواعد / Verification, Evidence, and Rule Governance

> يفرض الاختبارات والأدلة والإغلاق والتدقيق المستمر ويمنع القواعد اليتيمة أو الاستشارية الدائمة.

- **Rule #7 — Mock Debt Register** · `docs/system/RULES/rule_07_mock_debt_register.md`
- **Rule #11 — Session Closure Discipline (Plan-as-Code)** · `docs/system/RULES/rule_11_session_closure_discipline_plan_as_code.md`
- **Rule #15 — Root-Cause Discipline (No Band-Aid Fixes)** · `docs/system/RULES/rule_15_root_cause_discipline_no_band_aid_fixes.md`
- **Rule #17 — Acceptance-Metric Completeness (Verify Stage, DAL ≥ B)** · `docs/system/RULES/rule_17_acceptance_metric_completeness_verify_stage_dal_b.md`
- **Rule #19 — Industry-Benchmark Anchoring (DAL ≥ B Algorithms)** · `docs/system/RULES/rule_19_industry_benchmark_anchoring_dal_b_algorithms.md`
- **Rule #29 — Test Priority Discipline (Essential vs Optional, Profile-Based)** · `docs/system/RULES/rule_29_test_priority_discipline_essential_vs_optional_profile_based.md`
- **Rule #31 — Deep Inspection Discipline (Wizard ↔ Sim Parity)** · `docs/system/RULES/rule_31_deep_inspection_discipline_wizard_sim_parity.md`
- **Rule #33 — Observability & Structured Logging Discipline** · `docs/system/RULES/rule_33_observability_structured_logging_discipline.md`
- **Rule #38 — Inspection Verdict Discipline (الفَحص: اتّساق ≠ اكتمال)** · `docs/system/RULES/rule_38_inspection_verdict_discipline_الفحص_اتساق_اكتمال.md`
- **Rule #48 — (RETIRED 2026-06-04)** · `docs/system/RULES/rule_48_retired_2026_06_04.md`
- **Rule #58 — Rule-System Self-Audit (Meta-Rule)** · `docs/system/RULES/rule_58_rule_system_self_audit_meta_rule.md`
- **Rule #59 — Test-the-Tester Discipline (CI Gates Must Have Their Own Tests)** · `docs/system/RULES/rule_59_test_the_tester_discipline_ci_gates_must_have_their_own_test.md`
- **Rule #60 — Advisory Sunset Discipline (No Rule Stays Advisory Forever)** · `docs/system/RULES/rule_60_advisory_sunset_discipline_no_rule_stays_advisory_forever.md`
- **Rule #61 — Universal Scope Discipline (Rules Apply Everywhere They Should)** · `docs/system/RULES/rule_61_universal_scope_discipline_rules_apply_everywhere_they_shoul.md`
- **Rule #65 — Proactive Audit Cadence Enforcement (Rule #58 Has Teeth)** · `docs/system/RULES/rule_65_proactive_audit_cadence_enforcement_rule_58_has_teeth.md`
- **Rule #95 — Physical Validation Provenance Discipline (Reality Gap — Sim ↔ Hardware Validation Ladder)** · `docs/system/RULES/rule_95_physical_validation_provenance_discipline_reality_gap_sim_ha.md`
- **Rule #107 — Campaign Evidence Integrity Discipline (Machine-Gated Capture Validation)** · `docs/system/RULES/rule_107_campaign_evidence_integrity_discipline.md`

<!-- END AUTO-GENERATED RULES INDEX -->

---

## الفَحص الشامِل

التفاصيل والأسئلة السلطوية: `docs/system/RULES/_CHECKLIST.md`.

---

## 2. Parity & Hot Path Rules

التفاصيل السلطوية: `docs/system/RULES/_PARITY_AND_HOT_PATH.md`.

## 3. Workflow & Communication

التفاصيل السلطوية: `docs/system/RULES/_WORKFLOW_AND_COMMUNICATION.md`.

## 4. Project Snapshot (قَد يَكون stale — تَحقَّق مِن `PENDING_PLAN.md` وGit)

### Phase 8 — Navigation (مُكتَمِل 2026-05-07)

- ~3000 LOC C++17: WMM، lever_arm، air_data، alignment، EKF15، EKF22، calibration (gyro_bias، accel_sixpos، mag_ellipsoid، pitot_zero)
- 60 GoogleTests + 26 Python parity tests
- Eigen alignment fix: `EIGEN_MAKE_ALIGNED_OPERATOR_NEW` + `def_property` بَدَل `def_readwrite`
- SR Coverage: SR-TIM-003، SR-PER-005، SR-FDI-002، SR-PER-008 (DAL B)

### Wave 0..4 — UI/WASM Pipeline (مُكتَمِل)

- N1..N7: WASM Pipeline + Single Canvas + Constraint Badges + Valid Range + Color Tracks + Ballistic + Cross-Stage Coupling
- 286/286 C++ tests + 11/11 WASM parity + TS clean
- WASM output: 7.5 KB gzipped (budget 800 KB)

### Track B (مُغلَق 2026-05-10)

- C++ `ClosedLoopRunner` (146h + 123c) + 14 tests
- Tick body 100% C++ — Python فَقَط في factory construction
- 30/35 backends نَشطة (86%)
- 4 golden CSVs frozen، 14 regression tests
- مَحجوب على R4.0 MC + DAL-A reviewer config + ±15% gate

### R3.3.1 — LQR Controller (Sessions 1-3 مُكتَمِلة)

- DARE solver fixed-point (~150 LOC) + LqrController + LqrScheduler (1D Mach)
- 957/957 C++ + 1141/1141 Python
- 7 SR-CTL-LQR + 2 SR-CTL-SCHED

### R3.4.1 + Stevens 5 deliverables (مُكتَمِل 2026-05-09)

- OptimalPN + H∞ weights + PE monitor + Anti-Windup + ARX SysID
- +48 C++ tests + 15 SRs
- Stevens tracker: 10/11 closed (G6 word-length فَقَط مُتَبَقٍّ)

### R3.5.1 (UKF15) + R3.13 (Fleet v2) — مُكتَمِل

- UKF15 nonlinear estimator
- 10 fleet rockets golden trajectories + 77 parity tests
- Synthetic aero + thrust + sanity bounds [0.3×, 5×]

### R3.10 — Compliance Dashboard (4 tabs)

- AIAA G-077 + DO-178C + MIL-STD-882E + Traceability
- 80 vitest + 63 pytest، server-side classification (single source of truth)

### R5.10 — Property-Based Tests (مُكتَمِل)

- 56 property tests عَبر 5 مَلَفّات (quaternion، frame transforms، mass properties، EKF، atmosphere)
- CI profile: 56,000 stress invocations في 44 ثانية
- Hypothesis profiles: quick=100، ci=1000، thorough=10000

### R4.8.2..4 + R2.6.5/6/7 — Bridge Daemon Series (مُكتَمِل 2026-05-16)

- **R4.8.2** Bridge Daemon: SPSC ring + IServoHal + MockServoHal، 30/30 tests، 4 SRs DAL B
- **R4.8.3** Watchdog: 100 ms timeout → neutral، 49/49 tests، 3 SRs DAL B، PX4 mixer_module pattern reference
- **R4.8.4** WS Relay: ~600 LOC RFC 6455 hand-authored، 83/83 tests، 3 SRs DAL C، 0 deps added
- **R2.6.5/6/7 (historical snapshot)**: the former `flight_systems_init()` orchestrator was superseded by the current fail-closed package boot boundary; do not treat the deleted symbol or its old test counts as live architecture.

### R5.13.12 — Replay Determinism Audit (مُكتَمِل 2026-05-16)

- Round-trip read → re-emit → SHA-256 compare
- 11 replay determinism tests + 91 MCAP regression
- CLI: `tools/mcap_replay_audit.py`
- SR-MCAP-REPLAY-001 (DAL B)

---

## 5. Procurement (v5 closure 2026-05-12)

| Category | Items | Cost |
| --- | --- | --- |
| R2 §7.1 FMU | Pixhawk 6X ×2 | $1,200 |
| R2 §7.2 External | u-blox ZED-F9P + MS4525DO + BQ40Z80 | $250 |
| R5 §7.1 Tier-1 Bench | Thermal DIY + shaker + Saleae + load cell + USB-TC + tilt + E-stop | $908 |
| R2 §4 Operational | EE consultant + DAL-A reviewer + range + propellant + recovery + RF | $5.6K-8.8K |
| R4 §6B Servo Bench | HS-422 ×4 + EPOS4 + PCAN-USB + NUCLEO-H743ZI2 + RPi5 | ~$450 |
| STLINK-V3MINI | SWD + VCP probe | $400 |
| R5 §7.3 Tier-2 | Climate chamber + ED1 vibration + EMC + impact hammer | $2,500 |
| **Total** | — | **~$11.3K-14.45K** |
| **Remaining blocker** | — | **$0** |
- **Phases unblocked**: ~108+ sessions across R2/R3/R4/R5/R6 pre-stage
- **Layer coverage**: كُلّ الـ 8 طَبَقات 🟢 unblocked
- **Gating الوَحيد**: execution time (author bandwidth + reviewer scheduling + bench hours + range slots)

---

## 6. Repo Layout and Conventions

التفاصيل والـchecklists والأمثلة السلطوية: `docs/system/RULES/_REPOSITORY_CONVENTIONS.md`.
