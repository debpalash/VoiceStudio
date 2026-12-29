import { describe, expect, it } from 'vitest';
import {
  classifyInstallFailure,
  type FailureEvidence,
  type InstallFailureCode,
} from './installFailure';

// Text from real reports. When an issue reveals a new class, add it here.
const CORPUS: [string, FailureEvidence, InstallFailureCode][] = [
  [
    '#4835 Windows could not load the DLLs of the downloaded Python',
    {
      stage: 'setup_required',
      message: 'Runtime setup exited with code 2',
      logLines: [
        'Caused by: Querying Python at `~\\AppData\\Roaming\\VoiceStudio\\runtime\\.python\\cpython-3.11.16-windows-x86_64-none\\python.exe` failed with exit status exit code: 0xc0000135',
      ],
    },
    'SYSTEM_LIBRARY_PROBLEM',
  ],
  [
    '#4230 torch c10.dll failure under a very long runtime path',
    {
      stage: 'setup_required',
      message: 'Runtime setup exited with code 1',
      logLines: [
        `OSError: [WinError 1114] A dynamic link library (DLL) initialization routine failed. Error loading "D:\\${'a'.repeat(400)}\\torch\\lib\\c10.dll" or one of its dependencies.`,
      ],
    },
    'SYSTEM_LIBRARY_PROBLEM',
  ],
  [
    '#4230 torch c10.dll initialisation failed (outdated Visual C++ runtime)',
    {
      stage: 'setup_required',
      message:
        'Runtime setup exited with code 1; the import check stopped while importing "faster_whisper"',
      logLines: [
        'OSError: [WinError 1114] A dynamic link library (DLL) initialization routine failed. Error loading "~\\AppData\\Roaming\\VoiceStudio\\runtime\\project\\.venv\\Lib\\site-packages\\torch\\lib\\c10.dll" or one of its dependencies.',
      ],
    },
    'SYSTEM_LIBRARY_PROBLEM',
  ],
  [
    '#3635 Smart App Control confirmed by the reporter',
    { stage: 'failed', message: 'spawn UNKNOWN', smartAppControl: 'on' },
    'WINDOWS_APP_CONTROL_BLOCKED',
  ],
  [
    '#3801 bare refusal, nothing else known',
    { stage: 'failed', message: 'spawn UNKNOWN' },
    'EXEC_REFUSED',
  ],
  [
    '#3748 torch download stuck at 12.9 MB',
    {
      stage: 'setup_required',
      message: 'Runtime setup exited with code 1',
      stalled: true,
      logLines: ['Download progress: 12.9 MB of ~3.2 GB at 3.5 MB/s from download-r2.pytorch.org'],
    },
    'RUNTIME_DOWNLOAD_STALLED',
  ],
  [
    '#3720 connection dropped during torch',
    {
      stage: 'setup_required',
      message: 'Runtime setup exited with code 1',
      logLines: [
        '× Failed to download `torch==2.8.0+cu128`',
        '╰─▶ peer closed connection without sending TLS close_notify:',
        'Runtime setup exited with code 1',
      ],
    },
    'RUNTIME_DOWNLOAD_INTERRUPTED',
  ],
  // Not from a report: uv's wording for these two.
  [
    'uv refused a certificate an HTTPS proxy replaced',
    {
      stage: 'setup_required',
      setupIssue: 'certificate',
      message:
        'Runtime setup exited with code 2\nerror: Failed to fetch\n  Caused by: invalid peer certificate: UnknownIssuer',
    },
    'CERTIFICATE_UNTRUSTED',
  ],
  [
    'uv could not write a file the antivirus took for a virus',
    {
      stage: 'setup_required',
      message:
        'Runtime setup exited with code 2\nerror: Failed to install: torch\n  Caused by: Operation did not complete successfully because the file contains a virus or potentially unwanted software. (os error 225)',
    },
    'ANTIVIRUS_BLOCKED',
  ],
  [
    '#3772 access violation',
    {
      stage: 'crashed',
      message:
        'Backend exited unexpectedly (exit code 3221225477). Last output: Windows fatal exception: access violation at …/torch/storage.py:470 in __getitem__',
    },
    'NATIVE_ACCESS_VIOLATION',
  ],
  [
    '#3684 illegal instruction',
    {
      stage: 'crashed',
      message:
        'Backend exited unexpectedly (exit code 3221225501). Last output: Windows fatal exception: code 0xc000001d at …/torch/nn/modules/linear.py:125 in forward',
    },
    'NATIVE_ILLEGAL_INSTRUCTION',
  ],
  [
    '#3713 silent startup timeout',
    {
      stage: 'failed',
      message:
        'Backend did not answer on port 3900 within 300 s (OMNIVOICE_STARTUP_BUDGET_S). It printed no output. Slow disks and antivirus scanning of the runtime folder are the usual cause.',
    },
    'STARTUP_TIMEOUT_SILENT',
  ],
  [
    '#3589 source checkout incomplete',
    {
      stage: 'failed',
      message:
        "The Python environment in C:\\PRG\\XDCODE\\PRJ\\VOZ is incomplete: ModuleNotFoundError: No module named 'torchvision'. Open a terminal in C:\\PRG\\XDCODE\\PRJ\\VOZ, run `bun run setup:api`, wait for it to finish, then restart.",
    },
    'SOURCE_ENV_INCOMPLETE',
  ],
  [
    '#3722 source checkout missing',
    {
      stage: 'failed',
      message:
        'The Python environment in D:\\VoiceStudio-main\\VoiceStudio-main is missing (no .venv\\Scripts\\python.exe). Open a terminal in D:\\VoiceStudio-main\\VoiceStudio-main, run `bun run setup:api`, wait for it to finish, then press Retry.',
    },
    'SOURCE_ENV_INCOMPLETE',
  ],
  [
    '#3704 port conflict',
    {
      stage: 'port_in_use',
      message:
        'Port 3900 is already in use by another application, and VoiceStudio could not free it.',
    },
    'PORT_IN_USE',
  ],
  [
    '#3612 named startup step',
    {
      stage: 'crashed',
      message:
        "Backend failed to start during 'api_routes' (exit code 1): 'NoneType' object has no attribute",
    },
    'BACKEND_STARTUP_FAILED',
  ],
  [
    '#3780 ROCm missing',
    { stage: 'setup_required', message: 'AMD GPU — ROCm not configured' },
    'ROCM_NOT_CONFIGURED',
  ],
  [
    '#3209 DLL refused by policy',
    {
      stage: 'crashed',
      message: 'Backend exited (exit code 1).',
      logLines: [
        'ImportError: DLL load failed while importing _sqlite3: An Application Control policy has blocked this file.',
      ],
    },
    'WINDOWS_APP_CONTROL_BLOCKED',
  ],
  [
    '#3835 heap corruption, reported as a bare number',
    {
      stage: 'crashed',
      exitCode: 3221226356,
      message:
        'Backend exited unexpectedly (exit code 3221226356). Last output: Windows fatal exception: code 0xc0000374 at …/logging/__init__.py:624 in formatTime (from backend/services/tts_backend.py:2444 in _ensure_loaded)',
    },
    'NATIVE_CRASH',
  ],
  [
    '#3872 in-page error while a clone was loading',
    {
      stage: 'crashed',
      exitCode: 3221225478,
      message:
        'Backend exited unexpectedly (exit code 3221225478). Last output: 2026-11-08 08:59:40,719 WARNING [omnivoice.loop_stall] Event loop has not run for 432.9s; /health cannot answer.',
    },
    'NATIVE_IN_PAGE_ERROR',
  ],
  [
    '#3994 0.5.7 readiness probe refused, message without the program',
    { stage: 'failed', message: 'spawn UNKNOWN' },
    'EXEC_REFUSED',
  ],
  [
    '#5087 the engine before it still held the data folder',
    {
      stage: 'crashed',
      exitCode: 3,
      message:
        'Backend exited unexpectedly (exit code 3). Last output: frames = "".join(traceback.format_stack(limit=6)).strip()\nLast stderr:\ncore.runtime_owner.DataDirectoryBusy: Another VoiceStudio backend is already using C:\\Users\\me\\data. Quit VoiceStudio (or run "voicestudio stop"), or set OMNIVOICE_DATA_DIR to a different folder, then start this backend again.',
    },
    'RUNTIME_FILES_LOCKED',
  ],
];

describe('real reports classify to the right code', () => {
  it.each(CORPUS)('%s', (_name, evidence, code) => {
    expect(classifyInstallFailure(evidence)).toBe(code);
  });
});
