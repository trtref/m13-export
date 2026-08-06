/*
 * File: aplt.h
 *
 * Code generated for Simulink model 'aplt'.
 *
 * Model version                  : 20.2
 * Simulink Coder version         : 9.8 (R2022b) 13-May-2022
 * C/C++ source code generated on : Thu Feb 16 10:41:18 2023
 *
 * Target selection: ert.tlc
 * Embedded hardware selection: 32-bit Generic
 * Code generation objectives: Unspecified
 * Validation result: Not run
 */

#ifndef RTW_HEADER_aplt_h_
#define RTW_HEADER_aplt_h_
#ifndef aplt_COMMON_INCLUDES_
#define aplt_COMMON_INCLUDES_
#include "rtwtypes.h"
#endif                                 /* aplt_COMMON_INCLUDES_ */

/* Macros for accessing real-time model data structure */
#ifndef rtmGetErrorStatus
#define rtmGetErrorStatus(rtm)         ((rtm)->errorStatus)
#endif

#ifndef rtmSetErrorStatus
#define rtmSetErrorStatus(rtm, val)    ((rtm)->errorStatus = (val))
#endif

/* Forward declaration for rtModel */
typedef struct tag_RTM_aplt_T RT_MODEL_aplt_T;

/* Constant parameters (default storage) */
typedef struct {
  /* Expression: K_w_pitch_table'
   * Referenced by: '<S1>/kw_pitch'
   */
  real_T kw_pitch_tableData[120];

  /* Pooled Parameter (Expression: H)
   * Referenced by:
   *   '<S1>/ki_integ_acc'
   *   '<S1>/kiw_pitch'
   *   '<S1>/kp_integ_acc'
   *   '<S1>/kw_pitch'
   */
  real_T pooled2[10];

  /* Pooled Parameter (Expression: M)
   * Referenced by:
   *   '<S1>/ki_integ_acc'
   *   '<S1>/kiw_pitch'
   *   '<S1>/kp_integ_acc'
   *   '<S1>/kw_pitch'
   */
  real_T pooled3[12];

  /* Expression: Kiw_pitch_table'
   * Referenced by: '<S1>/kiw_pitch'
   */
  real_T kiw_pitch_tableData[120];

  /* Expression: Ki_integ_acc_table'
   * Referenced by: '<S1>/ki_integ_acc'
   */
  real_T ki_integ_acc_tableData[120];

  /* Expression: Kp_integ_acc_table'
   * Referenced by: '<S1>/kp_integ_acc'
   */
  real_T kp_integ_acc_tableData[120];

  /* Pooled Parameter (Expression: )
   * Referenced by:
   *   '<S1>/ki_integ_acc'
   *   '<S1>/kiw_pitch'
   *   '<S1>/kp_integ_acc'
   *   '<S1>/kw_pitch'
   */
  uint32_T pooled5[2];
} ConstP_aplt_T;

/* External inputs (root inport signals with default storage) */
typedef struct {
  real_T mach;                         /* '<Root>/mach' */
  real_T hm;                           /* '<Root>/hm' */
} ExtU_aplt_T;

/* External outputs (root outports fed by signals with default storage) */
typedef struct {
  real_T gain_acc[4];                  /* '<Root>/gain_acc' */
} ExtY_aplt_T;

/* Real-time Model Data Structure */
struct tag_RTM_aplt_T {
  const char_T * volatile errorStatus;
};

/* External inputs (root inport signals with default storage) */
extern ExtU_aplt_T aplt_U;

/* External outputs (root outports fed by signals with default storage) */
extern ExtY_aplt_T aplt_Y;

/* Constant parameters (default storage) */
extern const ConstP_aplt_T aplt_ConstP;

/* Model entry point functions */
extern void aplt_initialize(void);
extern void aplt_step(void);
extern void aplt_terminate(void);

/* Real-time Model object */
extern RT_MODEL_aplt_T *const aplt_M;

/*-
 * The generated code includes comments that allow you to trace directly
 * back to the appropriate location in the model.  The basic format
 * is <system>/block_name, where system is the system number (uniquely
 * assigned by Simulink) and block_name is the name of the block.
 *
 * Use the MATLAB hilite_system command to trace the generated code back
 * to the model.  For example,
 *
 * hilite_system('<S3>')    - opens system 3
 * hilite_system('<S3>/Kp') - opens and selects block Kp which resides in S3
 *
 * Here is the system hierarchy for this model
 *
 * '<Root>' : 'aplt'
 * '<S1>'   : 'aplt/acc_AutoPilot'
 */
#endif                                 /* RTW_HEADER_aplt_h_ */

/*
 * File trailer for generated code.
 *
 * [EOF]
 */

