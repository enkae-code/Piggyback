import base64
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SERVER = Path(__file__).with_name("refs_mcp.py")
NOT_FOUND = "ref not found"


class ReadIsolation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.vault = self.root / "vault"
        (self.vault / "refs").mkdir(parents=True)
        (self.vault / "media").mkdir()
        self.x = {
            "id": "opaque-X-123",
            "title": "X title",
            "verdict": "borrow",
            "image": "media/x.png",
            "slug": "secret-x",
        }
        self.y = {
            "id": "opaque-Y-456",
            "title": "Y title",
            "verdict": "love",
            "image": "media/y.png",
            "slug": "secret-y",
        }
        for ref in (self.x, self.y):
            (self.vault / "refs" / f"{ref['slug']}.md").write_text(
                "---\n"
                + "\n".join(f"{k}: {v}" for k, v in ref.items() if k != "slug")
                + "\n---\nPrivate note\n",
                encoding="utf-8",
            )
            (self.vault / "media" / f"{ref['slug'][-1]}.png").write_bytes(
                (ref["slug"] + " image bytes").encode()
            )
        self.a = self.root / "project-a"
        self.b = self.root / "project-b"
        self.a.mkdir()
        self.b.mkdir()
        self.approvals_a = self.a / "piggyback-refs.json"
        self.approvals_b = self.b / "piggyback-refs.json"
        self.write_approved(self.approvals_a, [self.x["id"]])
        self.write_approved(self.approvals_b, [self.y["id"]])

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def write_approved(path, approved):
        path.write_text(json.dumps({"approved": approved}), encoding="utf-8")

    def rpc(self, project, calls):
        args = [sys.executable, "-B", str(SERVER), "--vault", str(self.vault)]
        if project is not None:
            args += ["--project", str(project)]
        requests = [
            {"jsonrpc": "2.0", "id": i, "method": method, "params": params}
            for i, (method, params) in enumerate(calls, 1)
        ]
        proc = subprocess.run(
            args,
            input="".join(json.dumps(r) + "\n" for r in requests),
            text=True,
            capture_output=True,
            timeout=10,
            check=True,
        )
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def call_tool(self, project, tool, arguments=None):
        response = self.rpc(
            project, [("tools/call", {"name": tool, "arguments": arguments or {}})]
        )[0]
        if "error" in response:
            return response["error"]
        result = response["result"]
        if result.get("isError"):
            return {"message": result["content"][0]["text"]}
        return result

    def test_project_a_reads_approved_ref_and_image(self):
        listed = self.call_tool(self.a, "list_refs")["structuredContent"]["refs"]
        self.assertEqual([r["id"] for r in listed], [self.x["id"]])
        result = self.call_tool(self.a, "get_ref", {"id": self.x["id"]})
        self.assertEqual(result["structuredContent"]["id"], self.x["id"])
        self.assertEqual(
            base64.b64decode(result["structuredContent"]["image_base64"]), b"secret-x image bytes"
        )

    def test_project_b_and_unconfigured_session_cannot_read_x(self):
        b_list = self.call_tool(self.b, "list_refs")["structuredContent"]["refs"]
        self.assertEqual([r["id"] for r in b_list], [self.y["id"]])
        self.assertEqual(
            self.call_tool(self.b, "get_ref", {"id": self.x["id"]}).get("message"), NOT_FOUND
        )
        self.assertEqual(self.call_tool(None, "list_refs")["structuredContent"]["refs"], [])
        self.assertEqual(
            self.call_tool(None, "get_ref", {"id": self.x["id"]}).get("message"), NOT_FOUND
        )

    def test_withdrawal_blocks_a_fresh_session(self):
        self.write_approved(self.approvals_a, [])
        self.assertEqual(self.call_tool(self.a, "list_refs")["structuredContent"]["refs"], [])
        self.assertEqual(
            self.call_tool(self.a, "get_ref", {"id": self.x["id"]}).get("message"), NOT_FOUND
        )

    def test_invalid_ids_share_not_found_and_never_open_unindexed_paths(self):
        outside = self.root / "refs" / "x.md"
        outside.parent.mkdir()
        outside.write_text("canary", encoding="utf-8")
        unknown = self.call_tool(self.a, "get_ref", {"id": "random-absent-token"})["message"]
        self.assertEqual(unknown, NOT_FOUND)
        for rid in ("../refs/x", self.x["slug"], "X/../X", "z" * 10_000):
            with self.subTest(rid=rid[:20]):
                self.assertEqual(self.call_tool(self.a, "get_ref", {"id": rid})["message"], unknown)
        self.assertTrue(outside.exists())

    def test_git_add_excludes_kit_media_fingerprint_and_vault_slugs(self):
        repo = self.root / "site"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / ".gitignore").write_text(".piggyback/\n", encoding="utf-8")
        (repo / "piggyback-refs.json").write_text(
            json.dumps({"approved": [self.x["id"]]}), encoding="utf-8"
        )
        kit = repo / ".piggyback" / "kit"
        source_kit = Path("/home/brodey/projects/piggyback-evidence/release-0.2b/kits/nous-R1")
        shutil.copytree(source_kit, kit)
        subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
        paths = subprocess.run(
            ["git", "-C", str(repo), "diff", "--cached", "--name-only"],
            text=True,
            capture_output=True,
            check=True,
        ).stdout.splitlines()
        self.assertEqual(set(paths), {".gitignore", "piggyback-refs.json"})
        print(f"staged paths: {sorted(paths)}")
        staged = subprocess.run(
            ["git", "-C", str(repo), "diff", "--cached", "--binary"],
            capture_output=True,
            check=True,
        ).stdout
        for slug in (self.x["slug"], self.y["slug"]):
            self.assertNotIn(slug.encode(), staged)
        self.assertFalse(
            any(
                Path(p).suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif"}
                or Path(p).name == "fingerprint.json"
                for p in paths
            )
        )


if __name__ == "__main__":
    unittest.main()
