import io
import re
import tempfile
import unittest

from portal import create_app, add_user


class PortalFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.app = create_app(tmp.name)
        with self.app.app_context():
            for name in ("studio", "acorn", "birch"):
                add_user(name, "correct horse battery", name == "studio")
        self.browser = self.app.test_client()

    def token(self, page):
        return re.search(rb'name="csrf" value="([^"]+)"', page.data)[1].decode()

    def login(self, name):
        self.browser = self.app.test_client()
        page = self.browser.get("/login")
        return self.browser.post("/login", data=dict(csrf=self.token(page),
            username=name, password="correct horse battery"), follow_redirects=True)

    def test_publish_reopen_and_download_only_as_intended_client(self):
        self.login("studio")
        page = self.browser.get("/workspace/acorn")
        for kind, title in [("milestone", "Design approval"), ("update", "Launch notes"),
                            ("file", "Brand pack")]:
            data = dict(kind=kind, title=title, detail="Ready for review", due="2026-12-14",
                        csrf=self.token(page))
            if kind == "file":
                data["upload"] = (io.BytesIO(b"\x00\xffbrand"), "brand.bin")
            page = self.browser.post("/workspace/acorn", data=data, follow_redirects=True)
            self.assertEqual(page.status_code, 200)
            self.assertIn(title.encode(), page.data)
        self.app = create_app(self.home)
        page = self.login("acorn")
        for title in (b"Design approval", b"Launch notes", b"Brand pack"):
            self.assertIn(title, page.data)
        url = re.search(rb'href="(/download/\d+)"', page.data)[1].decode()
        file = self.browser.get(url)
        self.assertEqual(file.data, b"\x00\xffbrand")
        self.assertIn("attachment", file.headers["Content-Disposition"])
        self.assertEqual(self.browser.post("/workspace/acorn", data=dict(
            csrf=self.token(page), kind="update", title="Unauthorized")).status_code, 403)
        other = self.login("birch")
        self.assertNotIn(b"Brand pack", other.data)
        self.assertEqual(self.browser.get("/workspace/acorn").status_code, 404)
        self.assertEqual(self.browser.get(url).status_code, 404)
        self.browser.post("/logout", data=dict(csrf=self.token(other)))
        self.assertEqual(self.browser.get(url).status_code, 302)

    def test_only_agency_can_name_a_clients_project(self):
        page = self.login("studio")
        url = "/workspace/acorn/name"
        data = dict(csrf=self.token(page), title="  Coffee redesign  ")
        page = self.browser.post(url, data=data, follow_redirects=True)
        self.assertIn(b"<h1>Coffee redesign</h1>", page.data)
        self.assertIn(b"Coffee redesign", self.browser.get("/").data)
        for title in (" ", "a" * 121):
            self.assertEqual(self.browser.post(url, data={**data, "title": title}).status_code, 400)
        page = self.login("acorn")
        self.assertIn(b"<h1>Coffee redesign</h1>", page.data)
        self.assertEqual(self.browser.post(url, data=dict(csrf=self.token(page), title="Other")).status_code, 403)
        self.assertNotIn(b"Coffee redesign", self.login("birch").data)

    def test_reject_bad_credentials_csrf_and_empty_file(self):
        page = self.browser.get("/login")
        self.assertEqual(self.browser.post("/login", data=dict(username="studio",
            csrf=self.token(page), password="wrong")).status_code, 401)
        self.login("studio")
        self.assertEqual(self.browser.post("/workspace/birch", data=dict(
            kind="update", title="Missing token")).status_code, 403)
        page = self.browser.get("/workspace/birch")
        self.assertEqual(self.browser.post("/workspace/birch", data=dict(
            csrf=self.token(page), kind="file", title="Missing file")).status_code, 400)
