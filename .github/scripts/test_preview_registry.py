"""Offline regression tests for Preview registry checks."""
import hashlib
import importlib.util
import io
import re
import subprocess
from tempfile import TemporaryDirectory
from textwrap import dedent
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("registry", Path(__file__).with_name("check-registry.py"))
registry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registry)


class PublisherConcurrency(unittest.TestCase):
    def test_shared_workflow_queue_for_both_channels_and_stores(self):
        # A per-job lock would let other runs start between matrix targets.
        directory = Path(__file__).resolve().parents[1] / "workflows"
        for store in ("vscode", "openvsx"):
            with self.subTest(store=store):
                workflow = (directory / f"publish-{store}.yml").read_text()
                header = workflow.split("\njobs:", 1)[0]
                self.assertIn("  workflow_dispatch:", header)
                self.assertIn(f"types: [commerce-preview-{store}]", header)
                block, = re.findall(r"^concurrency:\n((?:  .+\n)+)", header, re.MULTILINE)
                settings = dict(line.strip().split(": ", 1) for line in block.splitlines())
                self.assertEqual(settings, {"group": "commerce-vibes-marketplace-publish",
                                            "queue": "max", "cancel-in-progress": "false"})


class MarketplaceStable(unittest.TestCase):
    def check(self, rows):
        extension = {"publisher": {"publisherName": "salesforce"},
                     "extensionName": registry.NAME, "versions": rows}
        with patch.object(registry, "read", return_value={"results": [{"extensions": [extension]}]}):
            return registry.marketplace("1.1.0", "1.1.2")

    def setUp(self):
        self.rows = [{"targetPlatform": t, "version": "1.1.0"} for t in sorted(registry.TARGETS)]

    def test_history_and_intermediate_preview(self):
        older = dict(self.rows[0], version="1.0.0")
        preview = dict(self.rows[0], version="1.1.1", properties=[
            {"key": "Microsoft.VisualStudio.Code.PreRelease", "value": "true"}])
        self.assertEqual(self.check([preview] + self.rows + [older]), {})

    def test_partial_rollout(self):
        for row in self.rows[1:]:
            row["version"] = "1.0.0"
        with self.assertRaisesRegex(SystemExit, "stable changed"):
            self.check(self.rows)

    def test_missing_target(self):
        with self.assertRaisesRegex(SystemExit, "stable changed"):
            self.check(self.rows[:-1])

    def test_newer_stable_on_one_target(self):
        with self.assertRaisesRegex(SystemExit, "stable changed"):
            self.check(self.rows + [dict(self.rows[0], version="1.1.1")])


class UploadRecovery(unittest.TestCase):
    target = "linux-x64"
    file = f"{registry.NAME}-{target}-1.1.1.vsix"
    url = "https://open-vsx.org/mock/package"
    hashes = {t: hashlib.sha256(t.encode()).hexdigest() for t in registry.TARGETS}

    def recover(self, store):
        registry.reconcile(store, "1.1.0", "1.1.1", self.hashes, self.file)

    def test_delayed_index_with_other_targets_still_missing(self):
        for store, query in [("vscode", "marketplace"), ("openvsx", "openvsx")]:
            with self.subTest(store=store), patch.object(registry, query, side_effect=[
                {}, {"win32-x64": self.url}, {self.target: self.url}
            ]), patch.object(registry.time, "sleep") as sleep, patch.object(
                registry, "urlopen", return_value=io.BytesIO(self.target.encode())
            ):
                self.recover(store)
                self.assertEqual(sleep.call_count, 2)

    def test_unconfirmed_upload_stops(self):
        with patch.object(registry, "marketplace", return_value={}) as query, patch.object(
            registry.time, "sleep"
        ), self.assertRaisesRegex(SystemExit, "upload unconfirmed"):
            self.recover("vscode")
        self.assertEqual(query.call_count, 7)

    def test_checksum_conflict_stops(self):
        with patch.object(registry, "openvsx", return_value={self.target: self.url}), patch.object(
            registry, "urlopen", return_value=io.BytesIO(b"wrong")
        ), self.assertRaisesRegex(SystemExit, "bytes differ"):
            self.recover("openvsx")

    def test_stable_instead_of_preview_stops(self):
        row = {"targetPlatform": self.target, "version": "1.1.1"}
        extension = {"publisher": {"publisherName": "salesforce"},
                     "extensionName": registry.NAME, "versions": [row]}
        with patch.object(registry, "read", return_value={"results": [{"extensions": [extension]}]}), self.assertRaisesRegex(
            SystemExit, "stable changed"
        ):
            self.recover("vscode")


class PublishLoop(unittest.TestCase):
    def test_only_confirmed_uploads_allow_the_next_package(self):
        # Execute the actual shell loop with no executables on PATH.
        for store in ("vscode", "openvsx"):
            path = Path(__file__).resolve().parents[1] / "workflows" / f"publish-{store}.yml"
            workflow = path.read_text()
            start = workflow.index("          set -euo pipefail", workflow.index("Verify existing packages"))
            loop = dedent(workflow[start:workflow.index("      - name: Confirm registry", start)])
            stubs = """
curl() { echo ok; }
jq() { echo v1.1.0; }
npx() {
    case "$*" in
        *linux-x64*) echo duplicate; return 1 ;;
        *win32-x64*) echo published ;;
        *) return 2 ;;
    esac
}
python3() {
    [[ "$*" == ".github/scripts/check-registry.py $STORE reconcile $STABLE $TAG linux-x64.vsix" ]] || exit 3
    echo checked
    return "$RESULT"
}
"""
            for result in (0, 1):
                with self.subTest(store=store, result=result), TemporaryDirectory() as tmp:
                    Path(tmp, "pending").write_text("linux-x64.vsix\nwin32-x64.vsix\n")
                    run = subprocess.run(
                        ["/bin/bash", "-c", stubs + loop], capture_output=True, text=True,
                        env={"RUNNER_TEMP": tmp, "GITHUB_REPOSITORY": "mock", "STORE": store,
                             "PATH": tmp, "STABLE": "v1.1.0", "TAG": "preview-v1.1.1", "RESULT": str(result)})
                    self.assertEqual(run.returncode, result, run.stderr)
                    events = [line for line in run.stdout.splitlines() if not line.startswith("::")]
                    self.assertEqual(events, ["duplicate", "checked"] + ([] if result else ["published"]))


if __name__ == "__main__":
    unittest.main()
