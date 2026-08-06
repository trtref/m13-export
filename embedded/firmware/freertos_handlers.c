/* SPDX-License-Identifier: Apache-2.0
 * embedded/firmware/freertos_handlers.c — J-15.4 FreeRTOS hook stubs.
 *
 * FreeRTOS requires the application to provide these callback functions.
 * The vector table aliases (SVC_Handler etc.) are handled via #define
 * in FreeRTOSConfig.h so the port's strong symbols match the weak
 * symbols in the board's startup.S.
 *
 * @req SR-RT-BACKEND-FRTOS-001
 */

#include "FreeRTOSConfig.h"

#ifdef JIHAD_FREERTOS_USE_VENDOR

#include <FreeRTOS.h>
#include <task.h>
#include <stdint.h>

/* vApplicationStackOverflowHook — called by the kernel when a task's
 * stack overflows its watermark (configCHECK_FOR_STACK_OVERFLOW == 2).
 * Forwards to the JIHAD stack-guard manager via the C-linkage shim in
 * embedded/rt/freertos/stack_overflow_hook.cpp. */
extern void jihad_stack_overflow_trip(const char* task_name);

void vApplicationStackOverflowHook(TaskHandle_t xTask, char *pcTaskName)
{
    (void)xTask;
    jihad_stack_overflow_trip(pcTaskName);
    for (;;) { __asm volatile("bkpt 0xff"); }
}

/* vApplicationMallocFailedHook — heap_4.c allocation failure. */
void vApplicationMallocFailedHook(void)
{
    for (;;) { __asm volatile("bkpt 0xfe"); }
}

/* vApplicationGetIdleTaskMemory — required when configSUPPORT_STATIC_ALLOCATION. */
static StaticTask_t xIdleTaskTCB;
static StackType_t  uxIdleTaskStack[configMINIMAL_STACK_SIZE];

void vApplicationGetIdleTaskMemory(StaticTask_t **ppxIdleTaskTCBBuffer,
                                   StackType_t  **ppxIdleTaskStackBuffer,
                                   uint32_t      *pulIdleTaskStackSize)
{
    *ppxIdleTaskTCBBuffer   = &xIdleTaskTCB;
    *ppxIdleTaskStackBuffer = uxIdleTaskStack;
    *pulIdleTaskStackSize   = configMINIMAL_STACK_SIZE;
}

/* vApplicationGetTimerTaskMemory — required for software timers. */
static StaticTask_t xTimerTaskTCB;
static StackType_t  uxTimerTaskStack[configTIMER_TASK_STACK_DEPTH];

void vApplicationGetTimerTaskMemory(StaticTask_t **ppxTimerTaskTCBBuffer,
                                    StackType_t  **ppxTimerTaskStackBuffer,
                                    uint32_t      *pulTimerTaskStackSize)
{
    *ppxTimerTaskTCBBuffer   = &xTimerTaskTCB;
    *ppxTimerTaskStackBuffer = uxTimerTaskStack;
    *pulTimerTaskStackSize   = configTIMER_TASK_STACK_DEPTH;
}

#endif /* JIHAD_FREERTOS_USE_VENDOR */
