"""The Mac App Store terminal command runs in its own sandbox and meets the app
in their shared group container (store/mac-app-store.md)."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'cli'))
from voicestudio_cli import config, runtime  # noqa: E402

GROUP = 'TEAMID1234.sh.voicestudio.mac'


class SandboxPaths(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.executable = Path(self.temp.name) / 'voicestudio'
        self.executable.write_text('')
        self.env = patch.dict(os.environ, {}, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)
        for name in ('VOICESTUDIO_CONFIG', 'VOICESTUDIO_USER_DATA', 'XDG_CONFIG_HOME'):
            os.environ.pop(name, None)

    def frozen(self, manifest, platform='darwin'):
        self.executable.with_name('desktop.json').write_text(json.dumps(manifest))
        return [patch.object(sys, 'frozen', True, create=True),
                patch.object(sys, 'executable', str(self.executable)),
                patch.object(sys, 'platform', platform)]

    def run_with(self, patches, fn):
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        return fn()

    @unittest.skipIf(sys.platform == 'win32', 'the Mac App Store command reads the POSIX user database')
    def test_mac_app_store_command_uses_the_group_container_from_the_real_home(self):
        import pwd
        # $HOME may name a sandbox container; the user database has the real home.
        os.environ['HOME'] = '/sandbox/container/home'
        group = Path(pwd.getpwuid(os.getuid()).pw_dir) / 'Library/Group Containers' / GROUP
        self.run_with(self.frozen({'appGroup': GROUP, 'distribution': 'mac-app-store'}), lambda: None)
        self.assertEqual(config.sandbox_group_dir(), group)
        self.assertEqual(config.config_path(), group / 'voicestudio-cli/config.json')
        self.assertEqual(config.cache_dir(), group / 'voicestudio-cli/cache')
        self.assertEqual(runtime.user_data(), group)

    def test_explicit_overrides_still_win_in_the_sandbox(self):
        self.run_with(self.frozen({'appGroup': GROUP}), lambda: None)
        os.environ['VOICESTUDIO_CONFIG'] = str(Path(self.temp.name) / 'cfg.json')
        os.environ['VOICESTUDIO_USER_DATA'] = str(Path(self.temp.name) / 'profile')
        self.assertEqual(config.config_path(), Path(self.temp.name) / 'cfg.json')
        self.assertEqual(runtime.user_data(), Path(self.temp.name) / 'profile')

    def test_other_builds_keep_their_locations(self):
        self.run_with(self.frozen({'distribution': 'direct'}), lambda: None)
        self.assertIsNone(config.sandbox_group_dir())
        self.assertEqual(runtime.user_data(), Path.home() / 'Library/Application Support/VoiceStudio')

    def test_unfrozen_and_non_macos_runs_ignore_the_manifest(self):
        self.executable.with_name('desktop.json').write_text(json.dumps({'appGroup': GROUP}))
        with patch.object(sys, 'executable', str(self.executable)), patch.object(sys, 'platform', 'darwin'):
            self.assertIsNone(config.sandbox_group_dir())
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', str(self.executable)), \
                patch.object(sys, 'platform', 'linux'):
            self.assertIsNone(config.sandbox_group_dir())


if __name__ == '__main__':
    unittest.main()
