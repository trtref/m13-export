# ─────────────────────────────────────────────────────────────────────
# embedded/bootloader/signature_verify/tests/
# @req SR-BRD-003 SR-BRD-004
#
# Host-side tests for the SHA-256 primitive + signed-firmware
# orchestrator. The mock verifier is defined inline in the test file
# so no extra dependency is needed.
# ─────────────────────────────────────────────────────────────────────
set(_embedded_root "${CMAKE_CURRENT_SOURCE_DIR}/../../..")

add_executable(test_signature_verify
    test_signature_verify.cpp
)

if(TARGET GTest::gtest_main)
    target_link_libraries(test_signature_verify
        PRIVATE
            jihad_bootloader_signature_verify
            GTest::gtest
            GTest::gtest_main
    )
else()
    target_link_libraries(test_signature_verify
        PRIVATE
            jihad_bootloader_signature_verify
            gtest
            gtest_main
    )
endif()

add_test(NAME test_signature_verify
         COMMAND test_signature_verify)

# ─────────────────────────────────────────────────────────────────────
# v1.23 — libsodium-backed real-Ed25519 round-trip test.
# Only built when JIHAD_HAVE_LIBSODIUM is ON (parent CMakeLists detected
# libsodium at configure time). Otherwise this section is skipped and
# the round-trip coverage relies on the Python-side tests alone.
# ─────────────────────────────────────────────────────────────────────
if(JIHAD_HAVE_LIBSODIUM)
    add_executable(test_libsodium_round_trip
        test_libsodium_round_trip.cpp
    )
    # Inject the repo root so the cross-language test can locate the
    # Python tool (`py_glue/m13_py/server/partition_builder.py`) at
    # runtime even when the test binary is invoked from a CI sandbox.
    # CMAKE_SOURCE_DIR points at `embedded/`, so the repo root is the
    # parent directory.
    target_compile_definitions(test_libsodium_round_trip
        PRIVATE
            "JIHAD_REPO_ROOT_DEFAULT=\"${_embedded_root}/..\"")
    if(TARGET GTest::gtest_main)
        target_link_libraries(test_libsodium_round_trip
            PRIVATE
                jihad_bootloader_libsodium_verifier
                GTest::gtest
                GTest::gtest_main
        )
    else()
        target_link_libraries(test_libsodium_round_trip
            PRIVATE
                jihad_bootloader_libsodium_verifier
                gtest
                gtest_main
        )
    endif()
    add_test(NAME test_libsodium_round_trip
             COMMAND test_libsodium_round_trip)
endif()
