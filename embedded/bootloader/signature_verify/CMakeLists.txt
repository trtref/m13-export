# ─────────────────────────────────────────────────────────────────────
# embedded/bootloader/signature_verify/
# @req SR-BRD-003 SR-BRD-004
#
# Boot-time signed-firmware verification. Pure-C++ SHA-256 + abstract
# IEd25519Verifier interface + orchestrator that fails closed on any
# error. The concrete Ed25519 verifier comes from one of:
#   * Stm32H7PkaVerifier (FUTURE — on-chip PKA peripheral)
#   * LibsodiumVerifier  (FUTURE — host SITL only)
#   * MockSignatureVerifier (this CMakeLists — host tests only)
# ─────────────────────────────────────────────────────────────────────

add_library(jihad_bootloader_signature_verify STATIC
    sha256.cpp
    verify.cpp
)

target_include_directories(jihad_bootloader_signature_verify
    PUBLIC
        ${CMAKE_CURRENT_SOURCE_DIR}
)

# ARM Cortex-M7F clean: -fno-exceptions -fno-rtti at the library level
# so the bootloader region doesn't accidentally pull in libstdc++ EH
# machinery. (Inherited from the parent embedded/CMakeLists.txt on
# cross builds.)

# ─────────────────────────────────────────────────────────────────────
# v1.23 — Host-only libsodium-backed Ed25519 verifier (SR-BRD-004).
# Built ONLY when libsodium is available on the host AND we're not
# cross-compiling. NEVER linked into the flight firmware.
#
# Detection strategy: prefer pkg-config; fall back to find_path/find_library.
# Build is gated so CI runners without libsodium-dev still pass everything
# else (they just skip the round-trip test).
# ─────────────────────────────────────────────────────────────────────
if(NOT JIHAD_CROSS_COMPILE)
    find_path(SODIUM_INCLUDE_DIR sodium.h
        PATHS /usr/include /usr/local/include)
    find_library(SODIUM_LIBRARY NAMES sodium
        PATHS /usr/lib /usr/local/lib /usr/lib/x86_64-linux-gnu)
    if(SODIUM_INCLUDE_DIR AND SODIUM_LIBRARY)
        message(STATUS "libsodium found: ${SODIUM_LIBRARY} — building "
                       "LibsodiumVerifier for host-side round-trip tests.")
        add_library(jihad_bootloader_libsodium_verifier STATIC
            libsodium_verifier.cpp
        )
        target_include_directories(jihad_bootloader_libsodium_verifier
            PUBLIC
                ${CMAKE_CURRENT_SOURCE_DIR}
                ${SODIUM_INCLUDE_DIR}
        )
        target_compile_definitions(jihad_bootloader_libsodium_verifier
            PUBLIC JIHAD_HAVE_LIBSODIUM=1)
        target_link_libraries(jihad_bootloader_libsodium_verifier
            PUBLIC
                jihad_bootloader_signature_verify
                ${SODIUM_LIBRARY}
        )
        set(JIHAD_HAVE_LIBSODIUM ON CACHE INTERNAL
            "libsodium available for host round-trip tests")
    else()
        message(STATUS "libsodium NOT found — skipping "
                       "LibsodiumVerifier + round-trip test.")
        set(JIHAD_HAVE_LIBSODIUM OFF CACHE INTERNAL
            "libsodium unavailable")
    endif()
endif()

# Host tests subdirectory — only on host builds with tests enabled.
if(JIHAD_HAL_BUILD_TESTS AND NOT JIHAD_CROSS_COMPILE)
    add_subdirectory(tests)
endif()
