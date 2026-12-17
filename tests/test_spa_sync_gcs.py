"""Run the real steps of the spa-sync-gcs action against a stand-in for Cloud Storage."""

import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import yaml


ROOT = Path(__file__).resolve().parents[1]
ACTION = yaml.safe_load((ROOT / ".github/actions/spa-sync-gcs/action.yml").read_text(encoding="utf-8"))
FAKE = ROOT / "tests" / "fake_gcs.py"
RUN = subprocess.run
ASSET = "public, max-age=31536000, immutable"
NO_CACHE = "no-cache, no-store, must-revalidate"


def build(version, **extra):
    """A build whose index lists the files the page needs, one of them the same in every build."""
    files = {f"js/app.{version}.js": version, f"js/map.{version}.js": version, f"css/app.{version}.css": version,
             "img/enseña.same.svg": "logo", "img/photo.same.png": "photo"}
    return {"index.html": " ".join(files), **files, "frame.html": version, "robots.txt": version,
            "js/widget.js": version, "sitemap/part-1.xml": version, **extra}


class TestSpaSync(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        (self.temp / "bin").mkdir()
        for tool in ("gsutil", "gcloud"):
            shim = self.temp / "bin" / tool
            shim.write_text(f'#!/usr/bin/env bash\nexec "{Path(sys.executable).as_posix()}" '
                            f'"{FAKE.as_posix()}" {tool} "$@"\n', newline="\n")
            shim.chmod(0o755)

    def deploy(self, files, env=None, **inputs):
        """Run the action's steps in order, like a runner does. Returns the exit code and the output."""
        with tempfile.TemporaryDirectory(dir=self.temp) as folder:
            for name, text in files.items():
                path = Path(folder, "dist", name)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
            (self.temp / "history.jsonl").unlink(missing_ok=True)
            values = {**{name: spec.get("default", "") for name, spec in ACTION["inputs"].items()},
                      "bucket": "demo", "path_prefix": "chl", "source_dir": Path(folder, "dist").as_posix() + "/",
                      "gzip_extensions": "js,css,svg,txt", "asset_cache_control": ASSET,
                      "no_cache_paths": "robots.txt, js/widget.js,sitemap/part-1.xml,sitemap.xml", **inputs}
            output = Path(folder, "output")
            log = io.StringIO()
            for step in ACTION["runs"]["steps"]:
                if not all(values[name] for name in re.findall(r"inputs\.(\w+) != ''", step.get("if", ""))):
                    continue

                def fill(text):
                    return re.sub(r"\$\{\{ (?:inputs|steps\.prefix\.outputs)\.(\w+) \}\}",
                                  lambda match: values[match[1]], text)

                variables = {"RUNNER_TEMP": Path(folder).as_posix(), "GITHUB_OUTPUT": output.as_posix(),
                             "FAKE_GCS": self.temp.as_posix(), "MSYS_NO_PATHCONV": "1", **(env or {}),
                             "PATH": f"{self.temp / 'bin'}{os.pathsep}{os.environ['PATH']}",
                             **{name: fill(text) for name, text in step.get("env", {}).items()}}
                with patch.dict(os.environ, variables):
                    if step["shell"] == "python":
                        with contextlib.redirect_stdout(log), patch("subprocess.run", self.run_fake):
                            exec(fill(step["run"]), {})
                        continue
                    result = RUN([shutil.which("bash"), "--noprofile", "--norc", "-eo", "pipefail", "-c", fill(step["run"])],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
                log.write(result.stdout)
                if result.returncode:
                    return result.returncode, log.getvalue()
                if output.exists():
                    values.update(line.split("=", 1) for line in output.read_text().splitlines())
            return 0, log.getvalue()

    @staticmethod
    def run_fake(command, **options):
        return RUN([sys.executable, str(FAKE), *command], stderr=subprocess.DEVNULL, **options)

    @property
    def files(self):
        return json.loads((self.temp / "bucket.json").read_text(encoding="utf-8"))

    @property
    def moments(self):
        return [json.loads(line) for line in (self.temp / "history.jsonl").read_text(encoding="utf-8").splitlines()]

    def age_marks(self, days):
        files = self.files
        for file in files.values():
            if "customTime" in file:
                file["customTime"] = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        (self.temp / "bucket.json").write_text(json.dumps(files), encoding="utf-8")

    def assert_deployed(self, files, version):
        self.assertEqual(files["chl/index.html"]["text"], build(version)["index.html"])
        self.assert_page_works(files)

    def assert_page_works(self, files):
        for name in files["chl/index.html"]["text"].split():
            self.assertIn(f"chl/{name}", files)

    def test_page_works_at_every_moment_of_a_deploy(self):
        self.assertEqual(self.deploy(build("a"))[0], 0)
        self.assertEqual(self.deploy(build("b"))[0], 0)
        self.assertGreater(len(self.moments), 8)
        for files in self.moments:
            self.assert_page_works(files)
        self.assert_deployed(self.files, "b")

    def test_deploy_after_a_cancelled_one(self):
        self.deploy(build("a"))
        self.assertNotEqual(self.deploy(build("b"), env={"CANCEL_AFTER": "5"})[0], 0)
        self.assert_deployed(self.files, "a")
        self.assertEqual(self.deploy(build("c"))[0], 0)
        self.assert_deployed(self.files, "c")

    def test_headers(self):
        self.deploy(build("a"))
        self.deploy(build("b"))
        for name, cache_control, gzip in [
                ("js/app.b.js", ASSET, True), ("img/enseña.same.svg", ASSET, True), ("img/photo.same.png", ASSET, False),
                ("frame.html", ASSET, False), ("robots.txt", NO_CACHE, False), ("js/widget.js", NO_CACHE, False),
                ("sitemap/part-1.xml", NO_CACHE, False), ("index.html", NO_CACHE, False)]:
            with self.subTest(name):
                for files in self.moments:
                    if f"chl/{name}" in files:
                        file = files[f"chl/{name}"]
                        self.assertEqual((file["cacheControl"], file["gzip"]), (cache_control, gzip))

    def test_old_files_stay_for_a_while(self):
        self.deploy(build("a"))
        self.deploy(build("b"))
        self.age_marks(days=29)
        self.deploy(build("b"))
        self.assertIn("chl/js/map.a.js", self.files)
        self.age_marks(days=31)
        _, log = self.deploy(build("b"))
        self.assertEqual({name.removeprefix("chl/") for name in self.files}, set(build("b")))
        self.assertIn("0 from earlier ones are kept, 3 deleted", log)

    def test_file_that_returns_to_the_build_is_kept(self):
        self.deploy(build("a"))
        self.deploy(build("b"))
        self.age_marks(days=31)
        self.deploy(build("a"))
        self.assert_deployed(self.files, "a")
        self.assertNotIn("customTime", self.files["chl/js/app.a.js"])

    def test_zero_days_still_keeps_the_previous_build(self):
        for version in "abc":
            self.deploy(build(version), keep_old_files_days="0")
        self.assertNotIn("chl/js/app.a.js", self.files)
        self.assertIn("chl/js/app.b.js", self.files)
        self.assert_deployed(self.files, "c")

    def test_files_that_are_never_removed(self):
        self.deploy(build("a", **{"sitemap.xml": "a", "404.html": "a"}), fallback_path="404.html")
        self.deploy(build("a"), path_prefix="/dnk/")
        self.deploy(build("b", **{"404.html": "b"}), fallback_path="404.html", keep_old_files_days="0")
        self.deploy(build("b", **{"404.html": "b"}), fallback_path="404.html", keep_old_files_days="0")
        self.assertEqual(self.files["chl/sitemap.xml"]["text"], "a")
        self.assertEqual(self.files["chl/404.html"]["text"], "b")
        self.assertNotIn("chl/js/app.a.js", self.files)
        self.assertEqual({name for name in self.files if name.startswith("dnk/")}, {f"dnk/{name}" for name in build("a")})

    def test_cleanup_problem_does_not_fail_the_deploy(self):
        self.deploy(build("a"))
        code, log = self.deploy(build("b"), env={"GCLOUD_FAILS": "1"})
        self.assertEqual(code, 0)
        self.assertIn("::warning::Could not clean up old files", log)
        self.assert_deployed(self.files, "b")
        self.assertIn("chl/js/app.a.js", self.files)


if __name__ == "__main__":
    unittest.main()
