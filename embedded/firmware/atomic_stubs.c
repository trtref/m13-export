/* SPDX-License-Identifier: Apache-2.0
 * embedded/firmware/atomic_stubs.c — 64-bit atomic fallbacks for Cortex-M7.
 *
 * ARMv7-M has LDREX/STREX for 32-bit words only. GCC's __atomic_*_8
 * builtins call into libatomic which may not ship with the bare-metal
 * toolchain. These stubs use interrupt masking (PRIMASK) to provide
 * atomicity — safe on a single-core MCU. */

#include <stdint.h>
#include <string.h>

static inline uint32_t disable_irq(void)
{
    uint32_t pm;
    __asm__ volatile("mrs %0, primask\n cpsid i" : "=r"(pm) :: "memory");
    return pm;
}

static inline void restore_irq(uint32_t pm)
{
    __asm__ volatile("msr primask, %0" :: "r"(pm) : "memory");
}

uint64_t __atomic_load_8(const volatile void *p, int mo)
{
    (void)mo;
    uint32_t pm = disable_irq();
    uint64_t v;
    memcpy(&v, (const void *)p, 8);
    restore_irq(pm);
    return v;
}

void __atomic_store_8(volatile void *p, uint64_t val, int mo)
{
    (void)mo;
    uint32_t pm = disable_irq();
    memcpy((void *)p, &val, 8);
    restore_irq(pm);
}

uint64_t __atomic_exchange_8(volatile void *p, uint64_t val, int mo)
{
    (void)mo;
    uint32_t pm = disable_irq();
    uint64_t old;
    memcpy(&old, (void *)p, 8);
    memcpy((void *)p, &val, 8);
    restore_irq(pm);
    return old;
}

_Bool __atomic_compare_exchange_8(volatile void *p, void *expected,
                                  uint64_t desired, _Bool weak,
                                  int succ, int fail)
{
    (void)weak; (void)succ; (void)fail;
    uint32_t pm = disable_irq();
    uint64_t cur;
    memcpy(&cur, (void *)p, 8);
    uint64_t exp;
    memcpy(&exp, expected, 8);
    if (cur == exp) {
        memcpy((void *)p, &desired, 8);
        restore_irq(pm);
        return 1;
    }
    memcpy(expected, &cur, 8);
    restore_irq(pm);
    return 0;
}

uint64_t __atomic_fetch_add_8(volatile void *p, uint64_t val, int mo)
{
    (void)mo;
    uint32_t pm = disable_irq();
    uint64_t old;
    memcpy(&old, (void *)p, 8);
    uint64_t nv = old + val;
    memcpy((void *)p, &nv, 8);
    restore_irq(pm);
    return old;
}

uint64_t __atomic_fetch_sub_8(volatile void *p, uint64_t val, int mo)
{
    (void)mo;
    uint32_t pm = disable_irq();
    uint64_t old;
    memcpy(&old, (void *)p, 8);
    uint64_t nv = old - val;
    memcpy((void *)p, &nv, 8);
    restore_irq(pm);
    return old;
}
