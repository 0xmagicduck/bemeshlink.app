import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "meshinsight" / "web" / "install-worker.sh"
COMPOSE = ROOT / "deploy" / "compute" / "compose.yaml"


class WorkerInstallerTest(unittest.TestCase):
    def test_parses(self):
        done = subprocess.run([shutil.which("sh"), "-n", str(INSTALLER)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_plain_docker_keeps_the_compose_isolation(self):
        script = INSTALLER.read_text()
        compose = COMPOSE.read_text()
        self.assertNotIn("docker compose", script)
        for flag in ("--read-only", "--cap-drop ALL", "no-new-privileges:true", "--internal",
                     "gateway_mode_ipv4=isolated", "memory=512m", "--pids-limit 64", "HTTPS_PROXY=http://egress:3128",
                     "nosuid,nodev", "--healthcheck"):
            self.assertIn(flag, script)
        for setting in ("read_only: true", "internal: true", "gateway_mode_ipv4: isolated", "mem_limit: 512m",
                        "pids_limit: 64", "HTTPS_PROXY: http://egress:3128", "--healthcheck"):
            self.assertIn(setting, compose)

    def test_never_runs_the_worker_as_root_and_rewrites_its_token(self):
        script = INSTALLER.read_text()
        self.assertIn('[ "$uid" -eq 0 ] && { uid=10001; gid=10001; }', script)
        self.assertRegex(script, re.compile(r'rm -f "\$HOME_DIR/token"\n.*> "\$HOME_DIR/token"', re.S))


if __name__ == "__main__":
    unittest.main()
