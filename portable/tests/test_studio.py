import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from akimbo.clients import clean, NoRedirect
from akimbo.runner import Coordinator, validate_files, expected_package
from akimbo.state import State, Blocked
from akimbo.templates import trusted_files, BUILD

class StateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.state=State(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_single_project(self):
        self.state.save({"id":"alpha","phase":"planning"})
        with self.assertRaises(sqlite3.IntegrityError):
            self.state.save({"id":"beta","phase":"discovery"})
        self.state.save({"id":"alpha","phase":"released"})
        self.state.save({"id":"beta","phase":"planning"})
        self.assertEqual(self.state.active()["id"],"beta")
    def test_concurrency(self):
        with self.state.lock():
            self.state.begin("manual")
            other=State(self.tmp.name)
            with self.assertRaises(Blocked):
                with other.lock(): pass
            with self.assertRaises(Blocked):other.begin("scheduled")
            self.state.finish("completed","done")
        self.assertEqual(self.state.setting("run")["status"],"completed")
    def test_crashed_run_not_silently_replaced(self):
        with self.state.lock():self.state.begin("manual")
        with self.assertRaises(Blocked):self.state.begin("scheduled")
        self.state.recover()
        self.state.begin("manual")
        self.assertEqual(self.state.setting("run")["status"],"running")
    def test_pause_and_lost_lock(self):
        self.state.begin("manual")
        self.state.set("paused",True)
        with self.assertRaises(Blocked):self.state.heartbeat("Project Lead","merge")
        self.state.finish("blocked","paused")
        self.assertEqual(self.state.setting("run")["status"],"blocked")
    def test_private_dashboard_projection(self):
        self.state.save({"id":"alpha","phase":"planning","title":"A","files":{"private":"source"},"nonce":"private"})
        public=self.state.view()
        self.assertNotIn("files",public["projects"][0])
        self.assertNotIn("nonce",public["projects"][0])

class SecurityTests(unittest.TestCase):
    def test_generated_workflow_and_traversal_rejected(self):
        for path in ("../bad.py",".github/workflows/x.yml","private.env"):
            with self.assertRaises(Blocked):validate_files({path:"x"})
    def test_secret_like_data_and_exact_config_value_rejected(self):
        with patch.dict(os.environ,{"OPENAI_API_KEY":"test-only-secret-value"}):
            with self.assertRaises(Blocked):clean("test-only-secret-value")
        with self.assertRaises(Blocked):clean("-----BEGIN "+"PRIVATE KEY-----")
    def test_no_redirect(self):
        self.assertIsNone(NoRedirect().redirect_request(None,None,302,"redirect",{},"https://example.invalid"))
    def test_trusted_job_is_write_scoped_and_no_untrusted_exec_on_release(self):
        workflow=trusted_files("main")[".github/workflows/studio.yml"]
        read,release=workflow.split("  release:\n")
        self.assertIn("contents: read",read);self.assertIn("contents: write",release)
        self.assertIn("github.event_name == 'push'",release)
        self.assertIn("needs: test",release)
        self.assertNotIn("unittest",release)
        self.assertNotIn("project-0.1.0.pyz\" --help",release)
        self.assertNotIn("gh release upload",release)
    def test_package_digest_matches_real_builder(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d);(p/"src").mkdir();(p/".studio").mkdir()
            source="print('sample')\n"
            (p/"src/main.py").write_text(source);(p/".studio/build.py").write_text(BUILD)
            subprocess.run([sys.executable,"-I",str(p/".studio/build.py"),str(p/"dist")],check=True)
            import hashlib
            actual={x.name:(x.stat().st_size,"sha256:"+hashlib.sha256(x.read_bytes()).hexdigest()) for x in (p/"dist").iterdir()}
            self.assertEqual(actual,expected_package(source))

class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.s=State(self.tmp.name);self.s.begin("manual")
        self.dev=Mock();self.lead=Mock()
        with patch.dict(os.environ,{"STUDIO_OWNER":"testowner","STUDIO_ENABLE_LEAD_MERGE":"1"}):
            self.c=Coordinator(self.s,self.dev,self.lead,Mock(),poll_seconds=0)
        self.p={"id":"test-project","repo":"testowner/test-project","repo_id":112,"base":"main",
            "base_sha":"a"*40,"branch":"studio/implementation","head":"b"*40,"pr":5,
            "phase":"awaiting_merge","qa":{"head":"b"*40,"review":10,"summary":"QA pass"},
            "approval":{"head":"b"*40,"base":"a"*40,"review":11}}
    def tearDown(self):self.tmp.cleanup()
    def test_scope_guard(self):
        with self.assertRaises(Blocked):self.c.path({**self.p,"repo":"other/target"})
    def test_stale_head_rejected(self):
        self.dev.get.return_value={"head":{"sha":"c"*40}}
        with self.assertRaises(Blocked):self.c.pr_snapshot(self.p)
        self.lead.write.assert_not_called()
    def test_pending_ci_no_merge(self):
        self.c.pr_snapshot=Mock(return_value={"merged":False})
        self.dev.get.return_value=[{"id":10,"commit_id":"b"*40,"state":"COMMENTED"}]
        self.c.wait_ci=Mock(side_effect=Blocked("pending"))
        with self.assertRaises(Blocked):self.c.merge(self.p)
        self.lead.write.assert_not_called()
    def test_stale_qa_no_merge(self):
        self.p["qa"]["head"]="c"*40
        self.c.pr_snapshot=Mock(return_value={"merged":False})
        with self.assertRaises(Blocked):self.c.merge(self.p)
        self.lead.write.assert_not_called()
    def test_lead_merges_exact_head_only(self):
        opened={"merged":False,"mergeable":True}
        self.c.pr_snapshot=Mock(side_effect=[opened,opened,{"merged":True,"merge_commit_sha":"d"*40}])
        self.dev.get.side_effect=[
            [{"id":10,"commit_id":"b"*40,"state":"COMMENTED"}],
            {"object":{"sha":"a"*40}},
            [{"id":11,"commit_id":"b"*40,"state":"COMMENTED"}]]
        self.c.wait_ci=Mock(return_value={"id":7})
        self.c.ci=Mock(return_value={"id":7})
        self.c.check_files=Mock(return_value={})
        self.c.verify_contents=Mock(return_value={})
        self.lead.write.return_value={"merged":True,"sha":"d"*40}
        self.c.merge(self.p)
        self.lead.write.assert_called_once_with("/repos/testowner/test-project/pulls/5/merge","PUT",{"sha":"b"*40,"merge_method":"squash"})
        self.assertEqual(self.p["phase"],"deployment")
    def test_missing_release_assets_fail_closed(self):
        self.p.update(phase="deployment",merge_sha="d"*40,files={"src/main.py":"x=1"})
        self.c.wait_ci=Mock(return_value={"id":8})
        self.dev.get.side_effect=[{"draft":False,"prerelease":False,"assets":[]},{"object":{"sha":"d"*40,"type":"commit"}}]
        with self.assertRaises(Blocked):self.c.release(self.p)
        self.assertEqual(self.p["phase"],"deployment")
    def test_workflow_rejects_missing_test_check(self):
        self.dev.get.side_effect=[
          {"total_count":1,"workflow_runs":[{"id":9,"head_sha":"b"*40,"event":"pull_request","path":".github/workflows/studio.yml","status":"completed","conclusion":"success"}]},
          {"total_count":2,"jobs":[{"name":"test","status":"completed","conclusion":"success"},{"name":"release","status":"completed","conclusion":"skipped"}]},
          {"total_count":1,"check_runs":[{"name":"unrelated","head_sha":"b"*40,"status":"completed","conclusion":"success"}]}]
        with self.assertRaises(Blocked):self.c.ci(self.p,"b"*40,"pull_request")

if __name__=="__main__":unittest.main()
