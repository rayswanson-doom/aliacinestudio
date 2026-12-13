import tempfile
import unittest
from pathlib import Path

from tests import _path  # noqa: F401
from studio import network, paths


class PathsTests(unittest.TestCase):
    def test_platform_defaults(self):
        home = Path("/home/u")
        self.assertEqual(
            paths.default_data_dir({"LOCALAPPDATA": r"C:\L"}, "win32", home).name, "AliaCineStudio")
        self.assertIn("Application Support", str(paths.default_data_dir({}, "darwin", home)))
        self.assertEqual(paths.default_data_dir({}, "linux", home), home / ".local/share/AliaCineStudio")
        self.assertEqual(
            paths.default_data_dir({"XDG_DATA_HOME": "/x"}, "linux", home), Path("/x/AliaCineStudio"))

    def test_home_override_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(paths.validate_home(tmp), Path(tmp).resolve())
        for bad in ("relative/dir", "/", "/tmp/a\x00b"):
            with self.assertRaises(ValueError, msg=bad):
                paths.validate_home(bad)

    def test_ensure_and_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = paths.ensure_data_dir(Path(tmp) / "data")
            for name in paths.DATA_SUBDIRS:
                self.assertTrue((d / name).is_dir())
            template = Path(tmp) / "t.env"
            template.write_text("PORT=8765\n")
            self.assertTrue(paths.seed_env_file(d, template))
            (d / ".env").write_text("custom")
            self.assertFalse(paths.seed_env_file(d, template))  # never overwrites
            self.assertEqual((d / ".env").read_text(), "custom")


class NetworkTests(unittest.TestCase):
    def test_default_is_loopback(self):
        p = network.resolve_bind({})
        self.assertEqual((p.host, p.port, p.lan), ("127.0.0.1", 8765, False))

    def test_upstream_style_host_is_coerced(self):
        p = network.resolve_bind({"HOST": "0.0.0.0", "PORT": "9000"})
        self.assertEqual((p.host, p.port, p.lan), ("127.0.0.1", 9000, False))
        self.assertTrue(p.warnings)

    def test_lan_modes(self):
        self.assertEqual(network.resolve_bind({}, lan_flag=True).host, "0.0.0.0")
        self.assertTrue(network.resolve_bind({"ALIACINE_STUDIO_LAN": "1"}).lan)
        self.assertEqual(network.resolve_bind({}, lan_flag=True, host_arg="192.168.1.5").host, "192.168.1.5")

    def test_rejects_bad_input(self):
        for host in ("example.com", "1.2.3", "; rm -rf /"):
            with self.assertRaises(ValueError, msg=host):
                network.resolve_bind({}, host_arg=host)
        for port in ("0", "70000", "abc", "-1"):
            with self.assertRaises(ValueError, msg=port):
                network.parse_port(port)

    def test_localhost_alias(self):
        self.assertEqual(network.resolve_bind({}, host_arg="localhost").host, "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
