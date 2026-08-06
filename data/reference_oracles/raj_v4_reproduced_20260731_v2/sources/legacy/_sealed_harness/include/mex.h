#pragma once

// The physical model included by mex_sim.h does not use the MATLAB API.  The
// API is needed only by mex_sim.CPP, which this native inspection harness does
// not compile.

struct mxArray;
