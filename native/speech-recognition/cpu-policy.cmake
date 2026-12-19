# Pinned ggml requires its native probe path for MSVC ARM64. MSVC lacks
# -march, so the probes supply feature defines. Keep mandatory FMA detection
# but never ship optional instructions based on the CI runner's CPU.
# Match ggml's target selection when Visual Studio receives an explicit -A.
set(asr_arch "${CMAKE_GENERATOR_PLATFORM}")
if(NOT asr_arch)
    set(asr_arch "${CMAKE_SYSTEM_PROCESSOR}")
endif()
string(TOLOWER "${asr_arch}" asr_arch)
if(CMAKE_C_COMPILER_ID STREQUAL "MSVC" AND asr_arch MATCHES "^(arm64|aarch64)$")
    set(GGML_NATIVE ON CACHE BOOL "" FORCE)
    foreach(feature dotprod i8mm sve sme)
        set(GGML_MACHINE_SUPPORTS_${feature} OFF CACHE BOOL "" FORCE)
    endforeach()
else()
    set(GGML_NATIVE OFF CACHE BOOL "")
endif()
