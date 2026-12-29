import re
import shutil
import subprocess
import tarfile
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "meshinsight" / "web" / "install-worker.sh"
COMPOSE = ROOT / "deploy" / "compute" / "compose.yaml"

# Stand-ins for the tools the installer drives: every docker call is logged, the machine's
# cores, memory, architecture and GPU come from the environment.
FAKE_DOCKER = """#!/bin/sh
echo "$*" >> "$FAKE_LOG"
case "$1" in
  info) case "$*" in *NCPU*) echo "$FAKE_NCPU" ;; *MemTotal*) echo "$FAKE_MEM" ;; esac ;;
  version) echo 28.1.1 ;;
  inspect) exit 1 ;;
  network) [ "$2" = inspect ] && exit 1 ;;
  run) case "$*" in *"--gpus all --entrypoint /bin/true"*) [ "${FAKE_GPU:-0}" = 1 ] || exit 1 ;; esac ;;
esac
exit 0
"""
FAKE_CURL = """#!/bin/sh
out=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; http*) url="$1" ;; esac; shift
done
case "$url" in
  */enroll) echo '{"worker":"w","token":"0123456789abcdef0123456789abcdef.tok"}' ;;
  */bootstrap) echo '{"origin":"https://workers.example","space_host":"current.example"}' ;;
  *tarball*) cp "$FAKE_TARBALL" "$out" ;;
  *) exit 22 ;;
esac
"""
FAKE_UNAME = """#!/bin/sh
[ "$1" = -m ] && { echo "$FAKE_ARCH"; exit 0; }
exec /usr/bin/uname "$@"
"""
FAKE_NVIDIA = """#!/bin/sh
echo "GPU 0: NVIDIA GeForce RTX 4070 (UUID: GPU-x)"
"""


@unittest.skipUnless(shutil.which("sh"), "no POSIX shell")
class WorkerInstallerTest(unittest.TestCase):
    def test_parses(self):
        done = subprocess.run([shutil.which("sh"), "-n", str(INSTALLER)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_plain_docker_keeps_the_compose_isolation(self):
        script = INSTALLER.read_text()
        compose = COMPOSE.read_text()
        self.assertNotIn("docker compose", script)
        for flag in ("--read-only", "--cap-drop ALL", "no-new-privileges:true", "--internal",
                     "gateway_mode_ipv4=isolated", "--pids-limit 128", "HTTPS_PROXY=http://egress:3128",
                     "nosuid,nodev", "--healthcheck", "--cpu-shares 2", "dst=/cache,volume-nocopy"):
            self.assertIn(flag, script)
        for setting in ("read_only: true", "internal: true", "gateway_mode_ipv4: isolated", "pids_limit: 128",
                        "HTTPS_PROXY: http://egress:3128", "--healthcheck", "cpu_shares: 2", "/cache"):
            self.assertIn(setting, compose)

    def test_an_update_never_downloads_the_dependencies_again(self):
        stages = (ROOT / "deploy" / "compute" / "Dockerfile").read_text().split("\nFROM ")
        for name, base in (("cpu", "cpu-tools"), ("gpu", "gpu-tools")):
            stage = next(s for s in stages if s.startswith(f"{base} AS {name}\n"))
            self.assertIn("COPY meshinsight/", stage)
            self.assertNotIn("pip install", stage)
        for stage in stages:                       # no code under a dependency layer
            if "pip install" in stage:
                self.assertNotIn("COPY meshinsight/", stage.split("pip install")[0])

    def test_never_runs_the_worker_as_root_and_rewrites_its_token(self):
        script = INSTALLER.read_text()
        self.assertIn('[ "$uid" -eq 0 ] && { uid=10001; gid=10001; }', script)
        self.assertRegex(script, re.compile(r'rm -f "\$f"; printf .%s\\n. "\$t" > "\$f"', re.S))

    def install(self, *, ncpu, mem_mb, arch="aarch64", gpu=False, extra=None, before=lambda root: None):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            tools = [("docker", FAKE_DOCKER), ("curl", FAKE_CURL), ("uname", FAKE_UNAME)]
            if gpu:
                tools.append(("nvidia-smi", FAKE_NVIDIA))
            for name, body in tools:
                (bin_dir / name).write_text(body)
                (bin_dir / name).chmod(0o755)
            source = root / "source" / "repo-sha"
            (source / "deploy" / "compute").mkdir(parents=True)
            (source / "deploy" / "compute" / "Dockerfile").write_text("FROM scratch\n")
            with tarfile.open(root / "src.tgz", "w:gz") as tar:
                tar.add(source, arcname="repo-sha")
            before(root)
            log = root / "docker.log"
            env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(root), "FAKE_LOG": str(log),
                   "FAKE_NCPU": str(ncpu), "FAKE_MEM": str(mem_mb << 20), "FAKE_ARCH": arch,
                   "FAKE_GPU": "1" if gpu else "0", "FAKE_TARBALL": str(root / "src.tgz"),
                   "BEMESH_WORKER_UPDATES": "0", **(extra or {})}
            done = subprocess.run([shutil.which("sh"), str(INSTALLER)], env=env, capture_output=True, text=True,
                                  timeout=60)
            calls = log.read_text().splitlines() if log.exists() else []
            home = root / ".bemeshlink-worker"
            files = {p.name: p.read_text() for p in home.iterdir() if p.is_file()} if home.exists() else {}
            if "update.sh" in files:
                syntax = subprocess.run([shutil.which("sh"), "-n", str(home / "update.sh")], capture_output=True)
                self.assertEqual(syntax.returncode, 0)
            return done, calls, files

    @staticmethod
    def worker(calls, name="bemeshlink-worker"):
        return next(call for call in calls if call.startswith("run -d --name " + name + " "))

    def test_a_raspberry_pi_is_sized_from_its_cores_and_memory(self):
        done, calls, files = self.install(ncpu=4, mem_mb=1024)          # Raspberry Pi 4, 1 GB
        self.assertEqual(done.returncode, 0, done.stderr)
        run = self.worker(calls)
        self.assertIn("--cpus 4 --cpu-shares 2 --memory 665m", run)
        self.assertIn("BEMESH_WORKER_SLOTS=1", run)
        self.assertNotIn("--gpus", run)
        self.assertFalse(any(call.startswith("run -d --name bemeshlink-worker-gpu") for call in calls))
        self.assertIn("token", files)
        self.assertIn("BEMESH_WORKER_RESOURCE='auto'", files["install.env"])
        self.assertIn("--needs-update", files["update.sh"])
        done, calls, _ = self.install(ncpu=4, mem_mb=8192)              # Raspberry Pi 5, 8 GB
        self.assertIn("--memory 1728m", self.worker(calls))             # enough for a repeater's 3D model (compute/mesh.py)
        self.assertIn("BEMESH_WORKER_SLOTS=4", self.worker(calls))

    def test_an_update_forgets_the_retired_storage_host(self):
        # update.sh re-runs the installer with the host saved in install.env
        for saved, kept in (("s3.bemeshlink.app", "current.example"), ("own.example", "own.example"),
                            ("bucket.ams3.digitaloceanspaces.com", "current.example")):
            _, _, files = self.install(ncpu=4, mem_mb=1024, extra={"BEMESH_WORKER_SPACE_HOST": saved})
            self.assertIn(f"SPACE_HOST='{kept}'", files["install.env"])

    def test_a_gpu_gets_its_own_worker_and_keeps_a_core_to_feed_it(self):
        done, calls, files = self.install(ncpu=12, mem_mb=32768, arch="x86_64", gpu=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--cpus 11", self.worker(calls))
        self.assertIn("BEMESH_WORKER_SLOTS=11", self.worker(calls))
        gpu = self.worker(calls, "bemeshlink-worker-gpu")
        self.assertIn("--gpus all", gpu)
        self.assertIn("BEMESH_WORKER_RESOURCE=gpu", gpu)
        self.assertIn("token-gpu", files)
        self.assertIn("RTX 4070", done.stdout)
        self.assertIn("--cpus 2 --cpu-shares 2 --memory 3072m", gpu)
        # a trusted GPU worker trains only with 4096 MB, and an update keeps its size
        done, calls, files = self.install(ncpu=12, mem_mb=32768, arch="x86_64", gpu=True,
                                          extra={"BEMESH_WORKER_GPU_CPUS": "10", "BEMESH_WORKER_GPU_MEMORY_MB": "8192"})
        self.assertIn("--cpus 10 --cpu-shares 2 --memory 8192m", self.worker(calls, "bemeshlink-worker-gpu"))
        self.assertIn("BEMESH_WORKER_GPU_MEMORY_MB='8192'", files["install.env"])
        done, calls, _ = self.install(ncpu=12, mem_mb=32768, arch="x86_64", gpu=True,
                                      extra={"BEMESH_WORKER_RESOURCE": "cpu", "BEMESH_WORKER_CPUS": "3"})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("--cpus 3", self.worker(calls))
        self.assertFalse(any("--gpus all --entrypoint" in call for call in calls))

    def test_only_the_owner_s_option_equips_a_machine_for_the_photos(self):
        home = {"BEMESH_WORKER_RESOURCE": "gpu", "BEMESH_WORKER_PHOTOS": "1"}
        for extra in (None, {"BEMESH_WORKER_PHOTOS": "0"}):
            _, calls, files = self.install(ncpu=12, mem_mb=32768, arch="x86_64", gpu=True, extra=extra)
            self.assertEqual([call.split("PHOTOS=")[1][0] for call in calls if call.startswith("build ")], ["0", "0"])
            self.assertIn("--tmpfs /tmp:size=64m,", self.worker(calls))
            self.assertNotIn("memory-swap", self.worker(calls))
            self.assertNotIn("PHOTOS", files["install.env"])
        done, calls, files = self.install(ncpu=12, mem_mb=65536, arch="x86_64", gpu=True, extra=home)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([call.split("PHOTOS=")[1][0] for call in calls if call.startswith("build ")], ["0", "1"])     # the first only relays
        run = self.worker(calls, "bemeshlink-worker-gpu")
        self.assertIn("--memory-swap 13312m --ulimit core=0", run)      # photos never reach the disk
        self.assertIn("--tmpfs /tmp:size=1024m,noexec,nosuid,nodev", run)
        self.assertIn("--cpus 8 --cpu-shares 2 --memory 13312m", run)
        self.assertIn("BEMESH_WORKER_PHOTOS='1'", files["install.env"])     # an update keeps it
        done, calls, _ = self.install(ncpu=8, mem_mb=32768, arch="x86_64", extra={"BEMESH_WORKER_PHOTOS": "1"})
        self.assertIn("--memory 13248m", self.worker(calls))
        self.assertIn("BEMESH_WORKER_SLOTS=8", self.worker(calls))
        for machine, why in (({"mem_mb": 8192, "arch": "x86_64"}, "needs a worker of 6144 MB"), ({"mem_mb": 32768}, "needs an x86-64 machine")):
            done, calls, files = self.install(ncpu=4, extra={"BEMESH_WORKER_PHOTOS": "1"}, **machine)
            self.assertIn(why, done.stderr)
            self.assertEqual(files, {})
            self.assertFalse(any(call.startswith("rm ") for call in calls))     # the worker in place goes on

    def test_a_rented_server_lends_itself_whole(self):
        done, calls, files = self.install(ncpu=4, mem_mb=7940, arch="x86_64", extra={"BEMESH_WORKER_DEDICATED": "1"})
        self.assertEqual(done.returncode, 0, done.stderr)
        run = self.worker(calls)
        self.assertIn("--cpus 4 --cpu-shares 2 --memory 6916m", run)
        self.assertIn("MESHINSIGHT_WORKERS=4", run)
        self.assertIn("BEMESH_WORKER_SLOTS=4", run)
        self.assertIn("BEMESH_WORKER_DEDICATED='1'", files["install.env"])      # an update keeps it
        self.assertNotIn("too few", done.stderr)
        # the standby machine keeps room for the site (deploy/vps/README.md): a limit set by hand holds, and still takes the stages
        done, calls, _ = self.install(ncpu=8, mem_mb=24031, arch="x86_64",
                                      extra={"BEMESH_WORKER_DEDICATED": "1", "BEMESH_WORKER_MEMORY_MB": "8192"})
        self.assertIn("--memory 8192m", self.worker(calls))
        self.assertNotIn("too few", done.stderr)
        from meshinsight.remote import STAGE_NEEDS
        self.assertGreaterEqual(6916, STAGE_NEEDS["memory_mb"])
        self.assertIn(f'-lt {STAGE_NEEDS["memory_mb"]} ] || [ "$cpus" -lt {STAGE_NEEDS["cores"]} ]', INSTALLER.read_text())
        for ncpu, mem_mb, gpu in ((2, 3900, False), (2, 7940, False), (8, 3900, True), (1, 900, False)):
            done, calls, _ = self.install(ncpu=ncpu, mem_mb=mem_mb, arch="x86_64", gpu=gpu, extra={"BEMESH_WORKER_DEDICATED": "1"})
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertIn("too few", done.stderr)
        # the stages run on the processor: a card's worker alone would never get one
        done, calls, _ = self.install(ncpu=8, mem_mb=32768, arch="x86_64", gpu=True,
                                      extra={"BEMESH_WORKER_DEDICATED": "1", "BEMESH_WORKER_RESOURCE": "gpu"})
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(calls, [])
        done, calls, _ = self.install(ncpu=12, mem_mb=32768, arch="x86_64", gpu=True, extra={"BEMESH_WORKER_DEDICATED": "1"})
        self.assertIn(f"--memory {32768 - 1024 - 3072}m", self.worker(calls))     # beside the card's worker
        done, calls, _ = self.install(ncpu=4, mem_mb=7940, arch="x86_64")
        self.assertIn("--memory 1728m", self.worker(calls))                       # a volunteer lends no more than before
        self.assertNotIn("MESHINSIGHT_WORKERS", self.worker(calls))
        # the page about privacy promises that no scan photo goes to a rented machine
        done, calls, _ = self.install(ncpu=16, mem_mb=65536, arch="x86_64", extra={"BEMESH_WORKER_DEDICATED": "1", "BEMESH_WORKER_PHOTOS": "1"})
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(calls, [])

    def test_a_rented_server_checks_for_updates_every_five_minutes(self):
        crontab = '#!/bin/sh\n[ "$1" = -l ] || cat > "$HOME/.bemeshlink-worker/crontab"\n'
        def with_cron(root):
            (root / "bin" / "crontab").write_text(crontab)
            (root / "bin" / "crontab").chmod(0o755)
            (root / "bin" / "sudo").write_text("#!/bin/sh\nexit 1\n")            # no systemd timer: this test never touches the machine
            (root / "bin" / "sudo").chmod(0o755)
            (root / "bin" / "id").write_text("#!/bin/sh\necho 1000\n")
            (root / "bin" / "id").chmod(0o755)
        for dedicated, line in (("1", "*/5 * * * * "), ("0", None)):
            done, _, files = self.install(ncpu=4, mem_mb=7940, arch="x86_64", before=with_cron,
                                          extra={"BEMESH_WORKER_DEDICATED": dedicated, "BEMESH_WORKER_UPDATES": "1"})
            self.assertEqual(done.returncode, 0, done.stderr)
            if line:
                self.assertTrue(files["crontab"].startswith(line), files["crontab"])
                self.assertIn("every 5 minutes (cron)", done.stdout)
            else:
                self.assertRegex(files["crontab"], r"^\d+ \* \* \* \* ")

    def test_a_token_that_root_took_over_is_read_and_not_replaced(self):
        def after_an_update_by_root(root):
            home = root / ".bemeshlink-worker"
            home.mkdir()
            (home / "token").write_text("the.first.one\n")
            (home / "token").chmod(0)
            (root / "bin" / "sudo").write_text('#!/bin/sh\n[ "$1" = cat ] && chmod 600 "$2"\nexec "$@"\n')
            (root / "bin" / "sudo").chmod(0o755)
        done, _, files = self.install(ncpu=4, mem_mb=1024, before=after_an_update_by_root)
        self.assertEqual((done.returncode, files["token"]), (0, "the.first.one\n"), done.stderr)

    def test_the_photo_tools_are_those_of_the_site(self):
        site, tools = ((ROOT / "deploy" / path).read_text() for path in ("doks/Dockerfile", "compute/photos.sh"))
        for part in ("'pycolmap==4.2.1' 'onnxruntime>=1.20,<2' 'pillow>=11'", "/resolve/d7cd1a5619e74af544957590039dcc3268f68eab/onnx/model.onnx",
                     "76ab71c2558d9cc77f53b63724edcd2bf7a42da8eeda48abc41b3332d42e8a52"):
            self.assertIn(part, site)
            self.assertIn(part, tools)

    def test_unsupported_machines_are_refused_with_a_reason(self):
        done, calls, _ = self.install(ncpu=4, mem_mb=1024, arch="armv7l")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("64-bit", done.stderr)
        self.assertEqual(calls, [])
        done, _, _ = self.install(ncpu=4, mem_mb=512)
        self.assertIn("not enough memory", done.stderr)
        done, _, _ = self.install(ncpu=4, mem_mb=4096, extra={"BEMESH_WORKER_RESOURCE": "gpu"})
        self.assertIn("no NVIDIA GPU", done.stderr)


if __name__ == "__main__":
    unittest.main()
