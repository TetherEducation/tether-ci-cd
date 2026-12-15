"""Exercise the actual reusable workflow steps offline with PyYAML and Python 3."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml


WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
JOBS = [yaml.safe_load(p.read_text(encoding="utf-8"))["jobs"]
        for p in sorted(WORKFLOWS.glob("deploy-explorer-docker*.yml"))]
SERVICE = "demo-us"
OLD = "demo-us-00001-old"
NEW = "demo-us-00002-new"
IMAGE = "us-central1-docker.pkg.dev/project/images/demo"
DIGEST = "sha256:" + "a" * 64
CHILD = "sha256:" + "b" * 64
BUILT = f"{IMAGE}@{CHILD}"
LATEST = {"latestRevision": True, "percent": 100}
PIN = {"revisionName": OLD, "percent": 100}
TAG = {"revisionName": OLD, "tag": "trial"}
READY = [{"type": "Ready", "status": "True"}]


def script(jobs, job, step):
    return next(s["run"] for s in jobs[job]["steps"] if s.get("id") == step)


class TestCloudRun(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)
        self.summary = self.temp / "summary.md"
        (self.temp / "release").mkdir()
        self.artifact = self.temp / "release" / "image.txt"
        self.artifact.write_text(BUILT)
        env = patch.dict(os.environ, RUNNER_TEMP=temp.name, GITHUB_STEP_SUMMARY=str(self.summary),
                         SERVICE=SERVICE, REGION="us-central1", PROJECT_ID="project",
                         PROJECT_NUMBER="123", LABEL="us", IMAGE=IMAGE, DIGEST=DIGEST)
        env.start()
        self.addCleanup(env.stop)

    def test_same_checks_in_both_workflows(self):
        self.assertEqual(len(JOBS), 2)
        for ids in [("build", "resolve"), ("deploy", "deploy")]:
            self.assertEqual(script(JOBS[0], *ids), script(JOBS[1], *ids))
        for jobs in JOBS:
            self.assertEqual("docker/build-push-action@v6", next(
                s["uses"] for s in jobs["build"]["steps"] if s.get("id") == "push"))
            names = [s["with"]["name"] for job in jobs.values() for s in job["steps"]
                     if "-artifact@" in s.get("uses", "")]
            self.assertEqual(len(names), 3 if "migrate" in jobs else 2)
            self.assertEqual(len(set(names)), 1)
            self.assertIn("matrix.image_name", names[0])
            for job in jobs.values():
                for step in job["steps"]:
                    self.assertNotIn("update-traffic", step.get("run", ""))

    def resolve(self, manifest):
        with patch("subprocess.check_output", return_value=json.dumps(manifest)) as docker:
            exec(script(JOBS[0], "build", "resolve"), {})
        self.assertIn(f"{IMAGE}@{DIGEST}", docker.call_args.args[0])
        return (self.temp / "image.txt").read_text()

    def test_single_manifest(self):
        self.assertEqual(self.resolve({"config": {}}), f"{IMAGE}@{DIGEST}")

    def test_index_with_attestation(self):
        self.assertEqual(self.resolve({"manifests": [
            {"platform": {"os": "unknown", "architecture": "unknown"}, "digest": DIGEST},
            {"platform": {"os": "linux", "architecture": "amd64"}, "digest": CHILD},
        ]}), BUILT)

    def test_no_matching_image(self):
        with self.assertRaisesRegex(SystemExit, "linux/amd64"):
            self.resolve({"manifests": []})

    def deploy(self, *, policy=None, actual=None, after=None, image=BUILT, ready=NEW,
               created=NEW, conditions=READY, revision=NEW, error=None, writes=1):
        policy = policy or [LATEST]
        responses = [
            json.dumps({"spec": {"traffic": policy}}),
            revision,
            json.dumps({"status": {"conditions": conditions, "imageDigest": image}}),
            json.dumps({"spec": {"traffic": after or policy}, "status": {
                "conditions": READY, "latestReadyRevisionName": ready,
                "latestCreatedRevisionName": created,
                "traffic": actual or [{"revisionName": NEW, "percent": 100}]}}),
        ]
        output = io.StringIO()
        with patch("subprocess.check_output", side_effect=responses) as cli, contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit) if error else contextlib.nullcontext():
                exec(script(JOBS[0], "deploy", "deploy"), {})
        commands = [c.args[0] for c in cli.call_args_list]
        for args in commands:
            self.assertEqual(args[:2], ["gcloud", "run"])
            self.assertIn(args[3], ["describe", "update"])
        updates = [args for args in commands if args[3] == "update"]
        self.assertEqual(len(updates), writes)
        if writes:
            self.assertIn(BUILT, updates[0])
        if error:
            self.assertIn("::error", output.getvalue())
            self.assertIn(error, output.getvalue())
            self.assertFalse(self.summary.exists())
        else:
            self.assertIn(BUILT, self.summary.read_text())
            self.assertIn(NEW, self.summary.read_text())

    def test_normal_rollout_keeps_tag(self):
        self.deploy(policy=[LATEST, TAG], actual=[TAG, {"revisionName": NEW, "percent": 100}])

    def test_tagged_pin_stops_before_update(self):
        self.deploy(policy=[PIN, TAG], error="No traffic follows latest", writes=0)

    def test_deliberate_rollback_stops_before_update(self):
        self.deploy(policy=[PIN], error="rollback", writes=0)

    def test_split_uses_configured_share(self):
        old = dict(PIN, percent=85)
        self.deploy(policy=[old, dict(LATEST, percent=15)],
                    actual=[{"revisionName": NEW, "percent": 15}, old])
        self.assertIn("15%", self.summary.read_text())

    def test_wrong_share(self):
        self.deploy(policy=[dict(PIN, percent=85), dict(LATEST, percent=15)],
                    error="Traffic mismatch")

    def test_new_revision_but_old_still_serving(self):
        self.deploy(actual=[PIN], error="Traffic mismatch")

    def test_wrong_digest(self):
        self.deploy(image=f"{IMAGE}@{DIGEST}", error="Actual image")

    def test_wrong_build_artifact(self):
        self.artifact.write_text(f"another-image@{CHILD}")
        self.deploy(error="mismatched build image", writes=0)

    def test_policy_changed_during_update(self):
        self.deploy(after=[PIN], error="policy changed")

    def test_concurrent_deploy(self):
        self.deploy(created="demo-us-00003-next", error="latest ready revision")

    def test_unready_revision(self):
        self.deploy(conditions=[{"type": "Ready", "status": "False"}], error="not ready")

    def test_latest_ready_lags(self):
        self.deploy(ready=OLD, error="latest ready revision")

    def test_missing_created_revision(self):
        self.deploy(revision="", error="did not return a revision")

    def test_tag_removed_or_reassigned(self):
        for updated in ([LATEST], [LATEST, dict(TAG, revisionName="demo-us-00003-other")]):
            with self.subTest(updated=updated):
                self.deploy(policy=[LATEST, TAG], after=updated, error="policy changed")

    def test_tag_at_wrong_revision(self):
        self.deploy(policy=[LATEST, TAG], actual=[dict(TAG, revisionName=NEW, percent=100)],
                    error="Traffic tags")

    def test_tag_tracks_latest(self):
        self.deploy(policy=[dict(LATEST, tag="public")],
                    actual=[{"tag": "public", "revisionName": NEW, "percent": 100}])

    def test_merged_pin_and_alias_in_status(self):
        self.deploy(policy=[dict(PIN, percent=70), TAG, dict(LATEST, percent=30)],
                    actual=[dict(TAG, percent=70), {"revisionName": NEW, "percent": 30}])

    def contract(self, *, enabled=True, mount=True, token=True, custom=False, service="core"):
        source = "RUN --mount=type=secret,id=github_token,required=true pip install .\n" if mount else "FROM base\n"
        with patch.object(Path, "read_text", return_value=source), patch.dict(
                os.environ, GITHUB_REPOSITORY="TetherEducation/core", SERVICE=service,
                ENABLED=str(enabled).lower(), HAS_TOKEN=str(token).lower(),
                CUSTOM_ARGS=str(custom).lower()):
            exec(script(JOBS[0], "build", "core_contract"), {})

    def test_build_contract_and_legacy_rollout(self):
        self.contract(enabled=False, mount=False)
        self.contract()
        for params in ({"enabled": False}, {"mount": False}, {"token": False},
                       {"custom": True}, {"service": "users"}):
            with self.subTest(params=params), self.assertRaises(SystemExit):
                self.contract(**params)

    def test_core_build_uses_secret_mount_only(self):
        steps = {s["id"]: s for s in JOBS[0]["build"]["steps"] if "id" in s}
        self.assertEqual("inputs.core_buildkit", steps["core_args"]["if"])
        self.assertIn("!inputs.core_buildkit", steps["build_args"]["if"])
        push = steps["push"]["with"]
        self.assertIn("github_token={0}", push["secrets"])
        self.assertIn("inputs.core_buildkit", push["secrets"])
        self.assertIn("steps.core_args.outputs.args", push["build-args"])
        self.assertNotIn("secrets.", push["build-args"] + steps["core_args"]["run"])
        self.assertIn("INPUT_PROVIDER=gcp", steps["core_args"]["run"])

    def migrate(self, *, policy=None, core=True, source="gcp", key=True, before="5",
                executed="5", image=BUILT, job_source="gcp", expected_error=None):
        service_env = [{"name": "SECRET_SOURCE", "value": source}]
        if key:
            service_env.append({"name": "EXTERNALS_API_KEY", "valueFrom": {"secretKeyRef": {
                "name": "explorer-core-externals-api-key", "key": "latest"}}})
        container = {"image": BUILT, "env": [{"name": "SECRET_SOURCE", "value": job_source}]}

        def template(item):
            return {"template": {"spec": item}}

        service = {"spec": dict(template({"containers": [{"env": service_env}]}),
                                traffic=policy or [LATEST])}
        pinned = {"metadata": {"generation": 5}, "spec": template(template({"containers": [container]}))}
        job = {"metadata": {"generation": before}}
        execution = {"metadata": {"labels": {"run.googleapis.com/jobGeneration": executed}},
                     "spec": template({"containers": [dict(container, image=image)]})}
        data = [service, pinned, job, execution, job, execution]
        with patch("subprocess.check_output", side_effect=map(json.dumps, data)) as cli, \
                contextlib.redirect_stdout(io.StringIO()), \
                patch.dict(os.environ, CORE=str(core).lower(), JOB="demo-migrations"):
            with self.assertRaisesRegex(SystemExit, expected_error) if expected_error else contextlib.nullcontext():
                exec(script(JOBS[0], "migrate", "migrate"), {})
        return [call.args[0] for call in cli.call_args_list]

    def test_migrate_verifies_same_build_and_schema(self):
        commands = self.migrate(policy=[dict(LATEST, percent=10), dict(PIN, percent=90)])
        self.assertEqual([cmd[3] for cmd in commands],
                         ["describe", "update", "describe", "execute", "describe", "execute"])
        self.assertIn("--update-env-vars=SECRET_SOURCE=gcp", commands[1])
        self.assertEqual(BUILT, commands[1][commands[1].index("--image") + 1])
        self.assertIn("run,python3,manage.py,migrate_schemas,--check", commands[-1])
        for cmd in (commands[3], commands[-1]):
            self.assertIn("--wait", cmd)

    def test_other_django_service_preserves_settings(self):
        commands = self.migrate(core=False, key=False, source="auto", job_source="auto")
        self.assertNotIn("--update-env-vars=SECRET_SOURCE=gcp", commands[1])

    def test_block_before_pinning_job(self):
        for params, message in (({"policy": [PIN, TAG]}, "No traffic follows latest"),
                                ({"source": "auto"}, "requires GCP"),
                                ({"key": False}, "requires GCP")):
            with self.subTest(params=params):
                self.assertEqual(1, len(self.migrate(**params, expected_error=message)))
        self.artifact.write_text(f"different@{CHILD}")
        self.assertEqual([], self.migrate(expected_error="mismatched build image"))

    def test_migration_change_stops_rollout(self):
        for params, message, calls in (({"before": "7"}, "changed before", 3),
                                       ({"executed": "7"}, "changed during", 4),
                                       ({"image": f"{IMAGE}@{DIGEST}"}, "Unexpected migration image", 4),
                                       ({"job_source": "auto"}, "Missing GCP", 2)):
            with self.subTest(params=params):
                self.assertEqual(calls, len(self.migrate(**params, expected_error=message)))
