import os
import subprocess
import sys
from pathlib import Path

from django.test import Client, SimpleTestCase, TestCase, override_settings

from config import hosts

ROOT = Path(__file__).resolve().parents[2]
ON = {hosts.FLAG: "1"}
CODESPACE = "fluffy-train-8000.app.github.dev"


class HostRuleTests(SimpleTestCase):
    def test_default_is_local_only(self):
        self.assertFalse(hosts.container_hosts_enabled({}))
        for host in ("127.0.0.1", "localhost", "::1"):
            self.assertTrue(hosts.db_host_allowed(host, {}))
        self.assertFalse(hosts.db_host_allowed("db", {}))
        self.assertEqual(hosts.allowed_hosts({}), ["127.0.0.1", "localhost", "[::1]"])
        self.assertEqual(hosts.csrf_trusted_origins({}), [])

    def test_flag_values(self):
        for value in ("1", "true", "YES", " 1 "):
            self.assertTrue(hosts.container_hosts_enabled({hosts.FLAG: value}), value)
        for value in ("", "0", "false", "no", "2"):
            self.assertFalse(hosts.container_hosts_enabled({hosts.FLAG: value}), value)

    def test_flag_allows_compose_db_and_codespaces(self):
        self.assertTrue(hosts.db_host_allowed("db", ON))
        self.assertTrue(hosts.db_host_allowed("127.0.0.1", ON))
        self.assertIn(".app.github.dev", hosts.allowed_hosts(ON))
        self.assertIn("localhost", hosts.allowed_hosts(ON))
        self.assertEqual(hosts.csrf_trusted_origins(ON), ["https://*.app.github.dev"])

    def test_flag_does_not_open_arbitrary_db_hosts(self):
        for host in ("db.example.com", "192.0.2.5", "postgres", ""):
            self.assertFalse(hosts.db_host_allowed(host, ON), host)


class SettingsWiringTests(SimpleTestCase):
    """Import config.settings in a fresh interpreter with a given environment."""

    def load(self, **env):
        base = {k: v for k, v in os.environ.items()
                if not k.startswith(("POSTGRES_", "DJANGO_", "SCHOLAR_TRACE_"))}
        base.update({"DJANGO_SECRET_KEY": "test-secret", "POSTGRES_PASSWORD": "test-password",
                     hosts.FLAG: "0"}, **env)
        code = ("import json, config.settings as s; print(json.dumps("
                "[s.ALLOWED_HOSTS, s.CSRF_TRUSTED_ORIGINS, s.DATABASES['default']['HOST']]))")
        return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=base,
                              capture_output=True, text=True, timeout=60)

    def test_default_rejects_compose_db_host(self):
        result = self.load(POSTGRES_HOST="db")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ImproperlyConfigured", result.stderr)

    def test_default_hosts_unchanged(self):
        result = self.load(POSTGRES_HOST="127.0.0.1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(),
                         '[["127.0.0.1", "localhost", "[::1]"], [], "127.0.0.1"]')

    def test_flag_accepts_compose_db_host(self):
        result = self.load(POSTGRES_HOST="db", **ON)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.strip(),
            '[["127.0.0.1", "localhost", "[::1]", ".app.github.dev"], '
            '["https://*.app.github.dev"], "db"]')


class CodespacesRequestTests(TestCase):
    def post_project(self, **headers):
        client = Client(enforce_csrf_checks=True)
        page = client.get("/ui/projects/", HTTP_HOST="localhost:8000")
        token = page.cookies["csrftoken"].value
        return client.post("/ui/projects/", {"name": "課程報告", "project_type": "coursework",
                                             "csrfmiddlewaretoken": token}, **headers)

    def test_default_rejects_codespaces_host(self):
        response = Client().get("/ui/projects/", HTTP_HOST=CODESPACE)
        self.assertEqual(response.status_code, 400)

    def test_default_rejects_codespaces_origin(self):
        response = self.post_project(HTTP_HOST="localhost:8000",
                                     HTTP_ORIGIN=f"https://{CODESPACE}")
        self.assertEqual(response.status_code, 403)

    @override_settings(ALLOWED_HOSTS=hosts.allowed_hosts(ON),
                       CSRF_TRUSTED_ORIGINS=hosts.csrf_trusted_origins(ON))
    def test_flag_accepts_codespaces_host_and_origin(self):
        self.assertEqual(Client().get("/ui/projects/", HTTP_HOST=CODESPACE).status_code, 200)
        for host in (CODESPACE, "localhost:8000"):
            response = self.post_project(HTTP_HOST=host, HTTP_ORIGIN=f"https://{CODESPACE}")
            self.assertEqual(response.status_code, 302, host)
