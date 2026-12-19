# Pinned ggml requires its native probe path for MSVC ARM64. MSVC lacks
# -march, so the probes supply feature defines. Keep mandatory FMA detection
# but never ship optional instructions based on the CI runner's CPU.
if(CMAKE_C_COMPILER_ID STREQUAL "MSVC" AND CMAKE_SYSTEM_PROCESSOR MATCHES "^(ARM64|arm64|aarch64)$")
    set(GGML_NATIVE ON CACHE BOOL "" FORCE)
    foreach(feature dotprod i8mm sve sme)
        set(GGML_MACHINE_SUPPORTS_${feature} OFF CACHE BOOL "" FORCE)
    endforeach()
else()
    set(GGML_NATIVE OFF CACHE BOOL "")
endif()
