"""Configure the packaged transcription CPU policy without fetching the engine."""
import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("compiler,arch,target,native", [
    ("MSVC", "ARM64", "ARM64", "ON"),
    ("MSVC", "AMD64", "", "OFF"),
    ("MSVC", "ARM64", "x64", "OFF"),
    ("MSVC", "AMD64", "ARM64", "ON"),
    ("MSVC", "ARM64", "", "ON"),
    ("Clang", "ARM64", "", "OFF"),
    ("AppleClang", "arm64", "", "OFF"),
    ("GNU", "x86_64", "", "OFF"),
])
def test_speech_cpu_policy(tmp_path, compiler, arch, target, native):
    cmake = shutil.which("cmake")
    if not cmake:
        pytest.skip("CMake unavailable")
    source = Path(__file__).resolve().parents[1] / "native/speech-recognition"
    # Stop at the dependency boundary. Exercise CMake itself, including cache
    # entries left by a previous configure of the same build directory.
    check = tmp_path / "check.cmake"
    check.write_text(f"""
cmake_minimum_required(VERSION 3.20)
set(CMAKE_C_COMPILER_ID "{compiler}")
set(CMAKE_SYSTEM_PROCESSOR "{arch}")
set(CMAKE_GENERATOR_PLATFORM "{target}")
set(GGML_NATIVE OFF CACHE BOOL "")
include("{source.as_posix()}/cpu-policy.cmake")
if(NOT GGML_NATIVE STREQUAL "{native}")
    message(FATAL_ERROR "Unexpected GGML_NATIVE=${{GGML_NATIVE}}")
endif()
if(GGML_NATIVE)
    foreach(feature dotprod i8mm sve sme)
        if(NOT GGML_MACHINE_SUPPORTS_${{feature}} STREQUAL "OFF")
            message(FATAL_ERROR "Unbounded host feature ${{feature}}")
        endif()
    endforeach()
endif()
""")
    subprocess.run([cmake, "-P", str(check)], check=True)
