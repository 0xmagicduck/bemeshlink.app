"""The Modal side of the street scan reconstruction (meshinsight/recon.py --remote modal): what
crosses to the remote card and back, without Modal, torch or COLMAP."""
import io
import json
import sys
import tarfile
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from meshinsight import __version__, recon


def tar_of(files: dict) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class TestRemote(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.work = Path(self.tmp.name)
        (self.work / "blurred").mkdir()
        (self.work / "0001.jpg").write_bytes(b"ORIGINAL")      # an original: it must never be sent
        self.names = [f"{i:04d}.jpg" for i in range(1, 4)]
        for n in self.names:
            (self.work / "blurred" / n).write_bytes(b"blurred " + n.encode())
        self.positions = {n: {"idx": i, "lat": 50.85, "lon": 4.35} for i, n in enumerate(self.names, 1)}

    def tearDown(self):
        self.tmp.cleanup()

    def test_version_is_the_package_version(self):
        self.assertEqual(recon.version(), __version__)

    def test_job_holds_only_blurred_copies_and_their_positions(self):
        raw = recon.job(self.work, self.names, self.positions, recon.PROFILES["hd"])
        files = recon._members(raw, lambda n: True)
        self.assertEqual(sorted(files), ["blurred/0001.jpg", "blurred/0002.jpg", "blurred/0003.jpg", "job.json"])
        self.assertNotIn(b"ORIGINAL", raw)
        spec = json.loads(files["job.json"])
        self.assertEqual((spec["version"], spec["opts"]["max_side"]), (__version__, 0))
        self.assertEqual(sorted(spec["positions"]), self.names)

    def test_run_job_refuses_another_version(self):
        raw = tar_of({"job.json": json.dumps({"version": "0.0.1", "positions": {}, "opts": {}}).encode()})
        res = json.loads(recon._members(recon.run_job(raw), lambda n: True)["result.json"])
        self.assertEqual(res["status"], "refused")

    def test_run_job_reads_only_picture_names(self):
        seen = {}

        def fake(work, blurred, positions, opts, log=None):
            seen.update(names=blurred, files=sorted(p.name for p in (work / "blurred").iterdir()), opts=opts,
                        outside=(work.parent / "evil.jpg").exists())
            (work / "recon").mkdir()
            (work / "recon" / "scene.splat").write_bytes(b"\0" * 32)
            return {"status": "ok", "reliable": False, "metrics": {},
                    "artifacts": [{"path": "recon/scene.splat", "kind": "splat"}]}

        job = tar_of({"job.json": json.dumps({"version": __version__, "opts": {"steps": 10},
                                              "positions": {"0001.jpg": {"lat": 1, "lon": 2}}}).encode(),
                      "blurred/0001.jpg": b"a", "blurred/../evil.jpg": b"x", "blurred/x.png": b"y", "other": b"z"})
        with mock.patch.object(recon, "reconstruct", fake):
            out = recon._members(recon.run_job(job), lambda n: True)
        self.assertEqual(seen["names"], ["0001.jpg"])
        self.assertEqual(seen["files"], ["0001.jpg"])
        self.assertFalse(seen["outside"])
        self.assertEqual((seen["opts"]["steps"], seen["opts"]["max_side"]), (10, 0))      # hd profile, overridden
        self.assertEqual(sorted(out), ["recon/scene.splat", "result.json"])
        self.assertEqual(json.loads(out["result.json"])["compute"]["where"], "modal")

    def test_recon_job_reports_where_it_ran(self):
        job = tar_of({"job.json": json.dumps({"version": __version__, "opts": {}, "positions": {}}).encode()})
        with mock.patch.object(recon, "reconstruct", lambda *a, **k: {"status": "too-few-images", "artifacts": []}):
            out = recon._members(recon.run_job(job, where="worker"), lambda n: True)
        self.assertEqual(json.loads(out["result.json"])["compute"]["where"], "worker")

    def fake_modal(self, result: dict, extra: dict | None = None) -> str:
        """An interpreter standing in for the modal client: writes a fixed result tar."""
        raw = tar_of({"result.json": json.dumps(result).encode(), **(extra or {})})
        blob = self.work / "canned.tar"
        blob.write_bytes(raw)
        script = self.work / "fake_modal.py"
        script.write_text(textwrap.dedent(f"""
            import shutil, sys
            assert sys.argv[3] == "--call-modal", sys.argv
            shutil.copyfile({str(blob)!r}, sys.argv[-1])
        """))
        wrapper = self.work / "fake-python"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n")
        wrapper.chmod(0o755)
        return str(wrapper)

    def test_remote_writes_only_declared_returned_files(self):
        res = {"status": "ok", "reliable": True, "version": __version__, "metrics": {"gaussians": 1},
               "artifacts": [{"path": "recon/scene.splat", "kind": "splat"}, {"path": "recon/cameras.json", "kind": "cameras"},
                             {"path": "../escape", "kind": "splat"}]}
        py = self.fake_modal(res, {"recon/scene.splat": b"S" * 32, "../escape": b"no", "recon/other.bin": b"no"})
        out = recon.remote(self.work, self.names, self.positions, recon.PROFILES["hd"], modal_python=py)
        self.assertEqual(out["status"], "ok")
        self.assertEqual([a["path"] for a in out["artifacts"]], ["recon/scene.splat"])      # cameras did not come back
        self.assertEqual((self.work / "recon" / "scene.splat").read_bytes(), b"S" * 32)
        self.assertFalse((self.work / "escape").exists() or (self.work / "recon" / "other.bin").exists())
        self.assertFalse((self.work / "remote-job.tar").exists() or (self.work / "remote-result.tar").exists())
        self.assertIn("round_trip_s", out["compute"])

    def test_remote_falls_back_on_version_or_failure(self):
        py = self.fake_modal({"status": "ok", "version": "0.0.1"})
        self.assertIsNone(recon.remote(self.work, self.names, self.positions, recon.PROFILES["hd"], modal_python=py))
        failing = self.work / "fail-python"
        failing.write_text("#!/bin/sh\necho no token >&2\nexit 1\n")
        failing.chmod(0o755)
        logs = []
        self.assertIsNone(recon.remote(self.work, self.names, self.positions, recon.PROFILES["hd"],
                                       modal_python=str(failing), log=logs.append))
        self.assertIn("no token", logs[0])


class TestWorkerProvider(TestRemote):
    def fake_offload(self, result: dict | None) -> str:
        """An interpreter standing in for ``python -m meshinsight.compute offload``."""
        script = self.work / "fake_offload.py"
        if result is None:
            script.write_text("import sys\nprint('no trusted worker', file=sys.stderr)\nsys.exit(1)\n")
        else:
            blob = self.work / "canned-worker.tar"
            blob.write_bytes(tar_of({"result.json": json.dumps(result).encode(), "recon/scene.splat": b"W" * 32}))
            script.write_text(textwrap.dedent(f"""
                import shutil, sys
                assert sys.argv[1:5] == ["-m", "meshinsight.compute", "offload", "street-recon-v1"], sys.argv
                assert "--gpu-memory-mb" in sys.argv and "--runtime" in sys.argv, sys.argv
                shutil.copyfile({str(blob)!r}, sys.argv[6])
            """))
        wrapper = self.work / "fake-offload-python"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {script} \"$@\"\n")
        wrapper.chmod(0o755)
        return str(wrapper)

    def test_worker_result_is_used(self):
        res = {"status": "ok", "reliable": True, "version": __version__, "compute": {"where": "worker"},
               "artifacts": [{"path": "recon/scene.splat", "kind": "splat"}]}
        out = recon.remote_chain(self.work, self.names, self.positions, recon.PROFILES["hd"], ["worker", "modal"],
                                 offload_python=self.fake_offload(res), modal_python="/nonexistent")
        self.assertEqual((out["status"], out["compute"]["where"]), ("ok", "worker"))
        self.assertEqual((self.work / "recon" / "scene.splat").read_bytes(), b"W" * 32)

    def test_a_worker_side_failure_hands_over_to_modal(self):
        bad = {"status": "splat-failed", "reliable": False, "version": __version__, "compute": {"where": "worker"},
               "artifacts": []}
        modal = self.fake_modal({"status": "ok", "version": __version__, "compute": {"where": "modal"}, "artifacts": []})
        out = recon.remote_chain(self.work, self.names, self.positions, recon.PROFILES["hd"], ["worker", "modal"],
                                 offload_python=self.fake_offload(bad), modal_python=modal)
        self.assertEqual(out["compute"]["where"], "modal")

    def test_worker_then_modal_then_nothing(self):
        modal = self.fake_modal({"status": "ok", "version": __version__, "compute": {"where": "modal"}, "artifacts": []})
        logs = []
        out = recon.remote_chain(self.work, self.names, self.positions, recon.PROFILES["hd"], ["worker", "modal"],
                                 offload_python=self.fake_offload(None), modal_python=modal, log=logs.append)
        self.assertEqual(out["compute"]["where"], "modal")
        self.assertIn("no trusted worker", logs[0])
        failing = self.work / "fail-python"
        failing.write_text("#!/bin/sh\nexit 1\n")
        failing.chmod(0o755)
        self.assertIsNone(recon.remote_chain(self.work, self.names, self.positions, recon.PROFILES["hd"],
                                             ["worker", "modal"], offload_python=str(failing),
                                             modal_python=str(failing)))


class TestOffloadCommand(unittest.TestCase):
    def test_offload_cli_writes_the_result_or_fails(self):
        from meshinsight.compute import __main__ as cli, offload
        with tempfile.TemporaryDirectory() as tmp:
            job, out = Path(tmp) / "job", Path(tmp) / "out"
            job.write_bytes(b"in")
            argv = ["compute", "offload", "street-recon-v1", str(job), str(out), "--resource", "gpu",
                    "--runtime", "3000", "--priority", "5", "--gpu-memory-mb", "20000"]
            with mock.patch.object(sys, "argv", argv), mock.patch.object(offload, "run", return_value=b"res") as run:
                cli.main()
            self.assertEqual(out.read_bytes(), b"res")
            self.assertEqual(run.call_args.kwargs["needs"], {"gpu_memory_mb": 20000})
            with mock.patch.object(sys, "argv", argv), mock.patch.object(offload, "run", return_value=None):
                with self.assertRaises(SystemExit) as caught:
                    cli.main()
            self.assertEqual(caught.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
