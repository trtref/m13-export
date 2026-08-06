#pragma once

// Compatibility shim for the pre-standard header used by MAT_DEF.h.  Keep
// names in the global namespace to match the historical MSVC environment.
#include <iostream>

using std::cerr;
using std::cin;
using std::cout;
using std::endl;
using std::ios;
using std::istream;
using std::ostream;
