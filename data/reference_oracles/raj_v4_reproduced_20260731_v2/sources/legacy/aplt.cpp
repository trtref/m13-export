/*
 * File: aplt.c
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


#include "rtwtypes.h"
#include "aplt.h"

/* External inputs (root inport signals with default storage) */
ExtU_aplt_T aplt_U;

/* External outputs (root outports fed by signals with default storage) */
ExtY_aplt_T aplt_Y;

/* Real-time model */
static RT_MODEL_aplt_T aplt_M_;
RT_MODEL_aplt_T *const aplt_M = &aplt_M_;
static real_T look2_binlgpw(real_T u0, real_T u1, const real_T bp0[], const
  real_T bp1[], const real_T table[], const uint32_T maxIndex[], uint32_T stride);
static real_T look2_binlxpw(real_T u0, real_T u1, const real_T bp0[], const
  real_T bp1[], const real_T table[], const uint32_T maxIndex[], uint32_T stride);
static real_T look2_binlgpw(real_T u0, real_T u1, const real_T bp0[], const
  real_T bp1[], const real_T table[], const uint32_T maxIndex[], uint32_T stride)
{
  real_T fractions[2];
  real_T yL_0d0;
  real_T yL_0d1;
  uint32_T bpIdx;
  uint32_T iLeft;
  uint32_T iLeft_0;
  uint32_T iRght;

  /* Column-major Lookup 2-D
     Search method: 'binary'
     Use previous index: 'off'
     Interpolation method: 'Linear point-slope'
     Use last breakpoint for index at or above upper limit: 'off'
     Remove protection against out-of-range input in generated code: 'on'
   */
  /* Prelookup - Index and Fraction
     Index Search method: 'binary'
     Use previous index: 'off'
     Use last breakpoint for index at or above upper limit: 'off'
     Remove protection against out-of-range input in generated code: 'on'
   */
  /* Binary Search */
  bpIdx = maxIndex[0U] >> 1U;
  iLeft = 0U;
  iRght = maxIndex[0U];
  while (iRght - iLeft > 1U) {
    if (u0 < bp0[bpIdx]) {
      iRght = bpIdx;
    } else {
      iLeft = bpIdx;
    }

    bpIdx = (iRght + iLeft) >> 1U;
  }

  fractions[0U] = (u0 - bp0[iLeft]) / (bp0[iLeft + 1U] - bp0[iLeft]);

  /* Prelookup - Index and Fraction
     Index Search method: 'binary'
     Use previous index: 'off'
     Use last breakpoint for index at or above upper limit: 'off'
     Remove protection against out-of-range input in generated code: 'on'
   */
  /* Binary Search */
  bpIdx = maxIndex[1U] >> 1U;
  iLeft_0 = 0U;
  iRght = maxIndex[1U];
  while (iRght - iLeft_0 > 1U) {
    if (u1 < bp1[bpIdx]) {
      iRght = bpIdx;
    } else {
      iLeft_0 = bpIdx;
    }

    bpIdx = (iRght + iLeft_0) >> 1U;
  }

  /* Column-major Interpolation 2-D
     Interpolation method: 'Linear point-slope'
     Use last breakpoint for index at or above upper limit: 'off'
     Overflow mode: 'portable wrapping'
   */
  bpIdx = iLeft_0 * stride + iLeft;
  yL_0d0 = table[bpIdx];
  yL_0d0 += (table[bpIdx + 1U] - yL_0d0) * fractions[0U];
  bpIdx += stride;
  yL_0d1 = table[bpIdx];
  return (((table[bpIdx + 1U] - yL_0d1) * fractions[0U] + yL_0d1) - yL_0d0) *
    ((u1 - bp1[iLeft_0]) / (bp1[iLeft_0 + 1U] - bp1[iLeft_0])) + yL_0d0;
}

static real_T look2_binlxpw(real_T u0, real_T u1, const real_T bp0[], const
  real_T bp1[], const real_T table[], const uint32_T maxIndex[], uint32_T stride)
{
  real_T fractions[2];
  real_T frac;
  real_T yL_0d0;
  real_T yL_0d1;
  uint32_T bpIndices[2];
  uint32_T bpIdx;
  uint32_T iLeft;
  uint32_T iRght;

  /* Column-major Lookup 2-D
     Search method: 'binary'
     Use previous index: 'off'
     Interpolation method: 'Linear point-slope'
     Extrapolation method: 'Linear'
     Use last breakpoint for index at or above upper limit: 'off'
     Remove protection against out-of-range input in generated code: 'off'
   */
  /* Prelookup - Index and Fraction
     Index Search method: 'binary'
     Extrapolation method: 'Linear'
     Use previous index: 'off'
     Use last breakpoint for index at or above upper limit: 'off'
     Remove protection against out-of-range input in generated code: 'off'
   */
  if (u0 <= bp0[0U]) {
    iLeft = 0U;
    frac = (u0 - bp0[0U]) / (bp0[1U] - bp0[0U]);
  } else if (u0 < bp0[maxIndex[0U]]) {
    /* Binary Search */
    bpIdx = maxIndex[0U] >> 1U;
    iLeft = 0U;
    iRght = maxIndex[0U];
    while (iRght - iLeft > 1U) {
      if (u0 < bp0[bpIdx]) {
        iRght = bpIdx;
      } else {
        iLeft = bpIdx;
      }

      bpIdx = (iRght + iLeft) >> 1U;
    }

    frac = (u0 - bp0[iLeft]) / (bp0[iLeft + 1U] - bp0[iLeft]);
  } else {
    iLeft = maxIndex[0U] - 1U;
    frac = (u0 - bp0[maxIndex[0U] - 1U]) / (bp0[maxIndex[0U]] - bp0[maxIndex[0U]
      - 1U]);
  }

  fractions[0U] = frac;
  bpIndices[0U] = iLeft;

  /* Prelookup - Index and Fraction
     Index Search method: 'binary'
     Extrapolation method: 'Linear'
     Use previous index: 'off'
     Use last breakpoint for index at or above upper limit: 'off'
     Remove protection against out-of-range input in generated code: 'off'
   */
  if (u1 <= bp1[0U]) {
    iLeft = 0U;
    frac = (u1 - bp1[0U]) / (bp1[1U] - bp1[0U]);
  } else if (u1 < bp1[maxIndex[1U]]) {
    /* Binary Search */
    bpIdx = maxIndex[1U] >> 1U;
    iLeft = 0U;
    iRght = maxIndex[1U];
    while (iRght - iLeft > 1U) {
      if (u1 < bp1[bpIdx]) {
        iRght = bpIdx;
      } else {
        iLeft = bpIdx;
      }

      bpIdx = (iRght + iLeft) >> 1U;
    }

    frac = (u1 - bp1[iLeft]) / (bp1[iLeft + 1U] - bp1[iLeft]);
  } else {
    iLeft = maxIndex[1U] - 1U;
    frac = (u1 - bp1[maxIndex[1U] - 1U]) / (bp1[maxIndex[1U]] - bp1[maxIndex[1U]
      - 1U]);
  }

  /* Column-major Interpolation 2-D
     Interpolation method: 'Linear point-slope'
     Use last breakpoint for index at or above upper limit: 'off'
     Overflow mode: 'portable wrapping'
   */
  bpIdx = iLeft * stride + bpIndices[0U];
  yL_0d0 = table[bpIdx];
  yL_0d0 += (table[bpIdx + 1U] - yL_0d0) * fractions[0U];
  bpIdx += stride;
  yL_0d1 = table[bpIdx];
  return (((table[bpIdx + 1U] - yL_0d1) * fractions[0U] + yL_0d1) - yL_0d0) *
    frac + yL_0d0;
}

/* Model step function */
void aplt_step(void)
{
  real_T rtb_Saturation;
  real_T rtb_Saturation4;
  real_T u0;
  real_T u0_0;
  real_T u0_1;

  /* Saturate: '<S1>/Saturation1' incorporates:
   *  Inport: '<Root>/hm'
   */
  if (aplt_U.hm > 40000.0) {
    rtb_Saturation4 = 40000.0;
  } else if (aplt_U.hm < 0.0) {
    rtb_Saturation4 = 0.0;
  } else {
    rtb_Saturation4 = aplt_U.hm;
  }

  /* End of Saturate: '<S1>/Saturation1' */

  /* Saturate: '<S1>/Saturation' incorporates:
   *  Inport: '<Root>/mach'
   */
  if (aplt_U.mach > 12.0) {
    rtb_Saturation = 12.0;
  } else if (aplt_U.mach < 0.5) {
    rtb_Saturation = 0.5;
  } else {
    rtb_Saturation = aplt_U.mach;
  }

  /* End of Saturate: '<S1>/Saturation' */

  /* Lookup_n-D: '<S1>/kw_pitch' incorporates:
   *  Saturate: '<S1>/Saturation'
   *  Saturate: '<S1>/Saturation4'
   */
  u0 = look2_binlgpw(rtb_Saturation4, rtb_Saturation, aplt_ConstP.pooled2,
                     aplt_ConstP.pooled3, aplt_ConstP.kw_pitch_tableData,
                     aplt_ConstP.pooled5, 10U);

  /* Lookup_n-D: '<S1>/kiw_pitch' incorporates:
   *  Saturate: '<S1>/Saturation'
   *  Saturate: '<S1>/Saturation4'
   */
  u0_0 = look2_binlxpw(rtb_Saturation4, rtb_Saturation, aplt_ConstP.pooled2,
                       aplt_ConstP.pooled3, aplt_ConstP.kiw_pitch_tableData,
                       aplt_ConstP.pooled5, 10U);

  /* Lookup_n-D: '<S1>/ki_integ_acc' incorporates:
   *  Saturate: '<S1>/Saturation'
   *  Saturate: '<S1>/Saturation4'
   */
  u0_1 = look2_binlxpw(rtb_Saturation4, rtb_Saturation, aplt_ConstP.pooled2,
                       aplt_ConstP.pooled3, aplt_ConstP.ki_integ_acc_tableData,
                       aplt_ConstP.pooled5, 10U);

  /* Lookup_n-D: '<S1>/kp_integ_acc' incorporates:
   *  Saturate: '<S1>/Saturation'
   *  Saturate: '<S1>/Saturation4'
   */
  rtb_Saturation4 = look2_binlxpw(rtb_Saturation4, rtb_Saturation,
    aplt_ConstP.pooled2, aplt_ConstP.pooled3, aplt_ConstP.kp_integ_acc_tableData,
    aplt_ConstP.pooled5, 10U);

  /* Saturate: '<S1>/Saturation2' incorporates:
   *  Lookup_n-D: '<S1>/kw_pitch'
   */
  if (u0 > 10000.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[0] = 10000.0;
  } else if (u0 < 0.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[0] = 0.0;
  } else {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[0] = u0;
  }

  /* End of Saturate: '<S1>/Saturation2' */

  /* Saturate: '<S1>/Saturation5' incorporates:
   *  Lookup_n-D: '<S1>/kiw_pitch'
   */
  if (u0_0 > 10000.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[1] = 10000.0;
  } else if (u0_0 < 0.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[1] = 0.0;
  } else {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[1] = u0_0;
  }

  /* End of Saturate: '<S1>/Saturation5' */

  /* Saturate: '<S1>/Saturation3' incorporates:
   *  Lookup_n-D: '<S1>/ki_integ_acc'
   */
  if (u0_1 > 10000.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[2] = 10000.0;
  } else if (u0_1 < 0.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[2] = 0.0;
  } else {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[2] = 10.*u0_1;
  }

  /* End of Saturate: '<S1>/Saturation3' */

  /* Saturate: '<S1>/Saturation4' incorporates:
   *  Lookup_n-D: '<S1>/kp_integ_acc'
   */
  if (rtb_Saturation4 > 10000.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[3] = 10000.0;
  } else if (rtb_Saturation4 < 0.0) {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[3] = 0.0;
  } else {
    /* Outport: '<Root>/gain_acc' */
    aplt_Y.gain_acc[3] = 10.*rtb_Saturation4;
  }

  /* End of Saturate: '<S1>/Saturation4' */
}

/* Model initialize function */
void aplt_initialize(void)
{
  /* (no initialization code required) */
}

/* Model terminate function */
void aplt_terminate(void)
{
  /* (no terminate code required) */
}

/*
 * File trailer for generated code.
 *
 * [EOF]
 */
