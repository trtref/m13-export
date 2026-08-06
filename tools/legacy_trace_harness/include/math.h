#pragma once

#include_next <math.h>

// The legacy model owns a writable global named M_PI. GNU libc exposes M_PI
// as a preprocessor macro, unlike the MSVC environment that built the MEX.
#ifdef M_PI
#undef M_PI
#endif
