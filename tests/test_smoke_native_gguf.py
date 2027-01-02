"""Model-free tests for the standalone native GGUF smoke command."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "smoke-native-gguf.py"


class NativeSmokeTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "mock CLI uses a POSIX shebang")
    def test_native_smoke_guards_and_pcm(self):
        with tempfile.TemporaryDirectory() as directory:
            self.check_smoke(Path(directory))

    def check_smoke(self, tmp_path):
        binary = tmp_path / "mock-cli"
        binary.write_text(
            "#!/usr/bin/env python3\n"
            "import os, sys, wave\n"
            "assert os.environ['GGML_BACKEND'] == 'CPU'\n"
            "assert 'Intel Mac' in sys.stdin.read()\n"
            "with wave.open(sys.argv[sys.argv.index('-o') + 1], 'wb') as wav:\n"
            "    wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))\n"
            "    wav.writeframes(b'\\x01\\x00' * 48000)\n"
        )
        binary.chmod(0o755)
        model, codec, output = (tmp_path / name for name in ("model", "codec", "output.wav"))
        model.touch()
        codec.touch()
        cmd = [
            sys.executable, str(SCRIPT), "--binary", str(binary),
            "--model", str(model), "--codec", str(codec), "--output", str(output),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        assert "PASS: 2.00s WAV" in result.stdout
        result = subprocess.run(cmd, capture_output=True, text=True)
        assert result.returncode != 0
        assert "Refusing to overwrite" in result.stderr
        output.unlink()
        model.unlink()
        result = subprocess.run(cmd, capture_output=True, text=True)
        assert result.returncode != 0
        assert "Missing file" in result.stderr


    @unittest.skipIf(os.name == "nt", "mock CLI uses a POSIX shebang")
    def test_truncated_wav_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            binary = tmp_path / "mock-truncated-cli"
            binary.write_text(
                "#!/usr/bin/env python3\n"
                "import sys, wave\n"
                "out = sys.argv[sys.argv.index('-o') + 1]\n"
                "with wave.open(out, 'wb') as wav:\n"
                "    wav.setparams((1, 2, 24000, 0, 'NONE', 'not compressed'))\n"
                "    wav.writeframes(b'\\x01\\x00' * 48000)\n"
                "with open(out, 'r+b') as stream:\n"
                "    stream.truncate(46)\n"
            )
            binary.chmod(0o755)
            model, codec, output = (tmp_path / name for name in ("model", "codec", "output.wav"))
            model.touch()
            codec.touch()
            result = subprocess.run(
                [
                    sys.executable, str(SCRIPT), "--binary", str(binary),
                    "--model", str(model), "--codec", str(codec), "--output", str(output),
                ],
                capture_output=True, text=True,
            )
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("Truncated WAV payload", result.stderr)
