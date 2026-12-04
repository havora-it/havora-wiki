"""Modul wiki: Vertrag, Schema, Templates, Quadlets, Lizenzhinweis, Status und Einrichtung.

Rendert wie havora-core (Jinja2, StrictUndefined, Globals hostname, secret,
database, smtp, visibility, Filter b64encode), aber mit Stubs statt des
Pakets. Den Modulvertrag gegen das echte havora-core prüft die CI mit
havora module lint.
"""
import base64
import configparser
import copy
import json
import os
import subprocess
import sys
import urllib.parse
from pathlib import Path

import jinja2
import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "module"
META = yaml.safe_load((MODULE / "module.yaml").read_text())
SCHEMA = json.loads((MODULE / "schema.json").read_text())
WIKI = SCHEMA["properties"]["wiki"]
RELAY = {"local": True, "host": "mail.muster.de", "port": 4587, "encryption": "starttls",
         "username": "havora-smtp-wiki@muster.de", "password": 'Pw"0rd: #x',
         "sender": "Wiki <wiki@muster.de>"}
QUADLETS = sorted((MODULE / "quadlet").glob("*.container"))
LICENSE_URL = "https://github.com/outline/outline/blob/main/LICENSE"


def defaults(schema, value=None):
    value = {} if value is None else copy.deepcopy(value)
    for key, sub in schema.get("properties", {}).items():
        if key not in value and "default" in sub:
            value[key] = copy.deepcopy(sub["default"])
        if isinstance(value.get(key), dict) and "properties" in sub:
            value[key] = defaults(sub, value[key])
    return value


def config(wiki=None, mail=True):
    cfg = {
        "customer": {"id": "muster", "name": "Muster GmbH", "timezone": "Europe/Berlin"},
        "domain": {"primary": "muster.de", "hostnames": {}},
        "identity": {"realm": "AD.MUSTER.DE"},
        "users": [{"username": "chef", "admin": True}, {"username": "azubi"}],
        "wiki": defaults(WIKI, {"license_accepted": True, **(wiki or {})}),
    }
    if mail:
        cfg["mail"] = {}
    return cfg


def render(path, cfg, relay=RELAY, visibility="internal"):
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, keep_trailing_newline=True)
    env.filters["b64encode"] = lambda v: base64.b64encode(str(v).encode()).decode()
    env.globals.update(
        config=cfg,
        hostname=lambda label: f"{label}.{cfg['domain']['primary']}",
        secret=lambda name: f"secret{name.replace('_', '')}",
        database=lambda: {"name": "wiki", "user": "wiki", "port": 5432, "password": "Pw/x:1@"},
        smtp=lambda name=None: relay,
        visibility=lambda label: visibility,
    )
    return env.from_string(path.read_text()).render()


def env_lines(text):
    return dict(line.split("=", 1) for line in text.splitlines() if line and not line.startswith("#"))


# --- Lizenz ---------------------------------------------------------------

def test_license_notice_in_readme():
    """Fetter Lizenzhinweis ganz oben im README (Vorgabe Thorsten 2026-12-04)."""
    text = (ROOT / "README.md").read_text()
    head = text[:3000]
    assert "Business Source License 1.1" in head
    assert "**" in head and "nicht erlaubt" in head.lower()
    assert "eigene Organisation" in head
    assert LICENSE_URL in head and "https://www.getoutline.com/pricing" in text
    assert "keine Rechtsberatung" in head
    assert "license_accepted" in head
    # Verantwortung beim Betreiber, keine Haftung, AGPL §§ 15, 16
    assert "verantwortlich" in head and "Spille IT Solutions" in head
    assert "§§ 15" in text and "2030-10-23" in text
    # erster Abschnitt nach dem Titel ist der Hinweis
    first = [line for line in text.splitlines() if line.strip()][1]
    assert first.startswith("> **")


def test_license_accepted_required():
    jsonschema.Draft202012Validator.check_schema(SCHEMA)
    assert WIKI["required"] == ["license_accepted"] and "default" not in WIKI
    field = WIKI["properties"]["license_accepted"]
    assert field["const"] is True and field.get("x-havora-setup") == "ask"
    # Frage in havora module enable: höchstens 200 Zeichen (module_input)
    assert len(field["description"]) <= 200 and "Dritte" in field["description"]
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"wiki": {}}, SCHEMA)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"wiki": {"license_accepted": False}}, SCHEMA)
    jsonschema.validate({"wiki": {"license_accepted": True}}, SCHEMA)


def test_license_notice_in_module():
    notice = META["notices"][0]
    assert notice["when"] == "true" and notice["path"] == "wiki"
    for word in ("Business Source License 1.1", "eigene Organisation", "Dritte", "Rechtsberatung", LICENSE_URL):
        assert word in notice["message"]


# --- Vertrag und Schema ---------------------------------------------------

def test_schema_defaults_valid():
    cfg = config()
    jsonschema.validate({"wiki": cfg["wiki"]}, SCHEMA)
    w = cfg["wiki"]
    assert w["access"] == {"user_groups": ["havora-wiki-users"], "admin_groups": ["havora-wiki-admins"]}
    assert (w["default_role"], w["language"], w["upload_max_mb"]) == ("member", "de_DE", 100)


def test_module_contract():
    assert META["name"] == "wiki" and META["package"] == "havora-wiki"
    assert META["tier"] == "optional" and META["user"] == "hv-wiki"
    assert {"db", "identity", "proxy", "host"} <= set(META["requires"])
    assert META["databases"] == [{"name": "wiki", "extensions": ["uuid-ossp", "unaccent", "pg_trgm"]}]
    assert "valkey" not in META      # eigenes Valkey im Pod
    assert [d["name"] for d in META["datasets"]] == ["wiki", "wiki/data"]
    assert META["datasets"][1]["properties"] == {"recordsize": "1M"}
    (web,) = META["exposure"]
    assert (web["id"], web["class"], web["hostnames"]) == ("web", "internal", ["wiki"])
    assert "default" not in web
    (client,) = META["oidc_clients"]
    assert "public" not in client and client["token_endpoint_auth_method"] == "client_secret_post"
    assert client["redirect_uris"] == ["https://{{ hostname('wiki') }}/auth/oidc.callback"]
    assert client["allowed_groups"] == "config.wiki.access.user_groups + config.wiki.access.admin_groups"
    secrets = {s["name"]: s for s in META["secrets"]}
    assert secrets["wiki_secret"]["rotate"] == "never" and secrets["wiki_secret"]["rotate_note"]
    assert META["enable"] == ["havora-wiki-rundir.service", "havora-wiki-setup.timer"]
    names = {Path(q["file"]).stem for q in META["quadlets"]}
    assert set(META["healthchecks"]) <= names
    assert {p.stem for p in QUADLETS} | {"havora-wiki"} == names


def test_directory_groups():
    groups = META["directory"]["groups"]
    assert [g["name"]["config"] for g in groups] == ["wiki.access.user_groups", "wiki.access.admin_groups"]
    assert all(g["kind"] == "access" and g["initial_members"] == "admins" for g in groups)
    assert META["directory"]["refresh"] == [{"unit": "havora-wiki-setup.service"}]


# --- Templates ------------------------------------------------------------

def test_outline_env():
    env = env_lines(render(MODULE / "templates/outline.env.j2", config()))
    assert env["URL"] == "https://wiki.muster.de" and env["FORCE_HTTPS"] == "false"
    assert env["DATABASE_URL"] == "postgres://wiki:Pw%2Fx%3A1%40@169.254.1.3:5432/wiki"
    assert env["PGSSLMODE"] == "disable"
    redis = json.loads(base64.b64decode(env["REDIS_URL"].removeprefix("ioredis://")))
    assert redis == {"path": "/run/havora-wiki/valkey.sock", "password": "secretwikivalkey"}
    assert env["FILE_STORAGE"] == "local" and env["FILE_STORAGE_LOCAL_ROOT_DIR"] == "/var/lib/outline/data"
    assert env["FILE_STORAGE_UPLOAD_MAX_SIZE"] == "100000000"
    # nichts nach außen
    assert env["TELEMETRY"] == "false"
    for key in ("SENTRY_DSN", "GOOGLE_ANALYTICS_ID", "IFRAMELY_URL", "IFRAMELY_API_KEY", "CDN_URL", "DD_API_KEY"):
        assert env[key] == ""
    for prefix in ("SLACK_", "GOOGLE_CLIENT", "AZURE_", "DISCORD_", "GITHUB_", "GITLAB_", "FIGMA_", "LINEAR_",
                   "NOTION_", "DROPBOX_", "AWS_"):
        assert not any(k.startswith(prefix) for k in env), prefix
    assert env["OIDC_CLIENT_ID"] == "wiki" and env["OIDC_CLIENT_SECRET"] == "secretoidcwiki"
    assert env["OIDC_ISSUER_URL"] == "https://sso.muster.de"
    assert env["DEFAULT_LANGUAGE"] == "de_DE" and env["HAVORA_WIKI_SECRET"] == "secretwikisecret"
    assert "SECRET_KEY" not in env     # leitet lib/start ab
    assert env["SMTP_HOST"] == "mail.muster.de" and env["SMTP_PORT"] == "4587"
    assert env["SMTP_SECURE"] == "false" and env["SMTP_DISABLE_STARTTLS"] == "false"
    assert env["SMTP_PASSWORD"] == 'Pw"0rd: #x' and env["SMTP_FROM_EMAIL"] == "Wiki <wiki@muster.de>"


def test_outline_env_relay_variants():
    env = env_lines(render(MODULE / "templates/outline.env.j2", config(), relay=None))
    assert not any(k.startswith("SMTP_") for k in env)    # ohne SMTP kein Mail-Link
    tls = dict(RELAY, local=False, host="smtp.example.org", port=465, encryption="tls", username=None, password=None)
    env = env_lines(render(MODULE / "templates/outline.env.j2", config(), relay=tls))
    assert env["SMTP_SECURE"] == "true" and "SMTP_USERNAME" not in env and "SMTP_PASSWORD" not in env


def test_outline_env_rejects_newline():
    with pytest.raises(Exception):
        render(MODULE / "templates/outline.env.j2", config(), relay=dict(RELAY, sender="a\nB=1"))


def test_valkey_conf_socket_only():
    lines = render(MODULE / "templates/valkey.conf.j2", config()).splitlines()
    assert "port 0" in lines and "unixsocket /run/havora-wiki/valkey.sock" in lines
    assert 'requirepass "secretwikivalkey"' in lines and 'save ""' in lines


def test_setup_json():
    s = json.loads(render(MODULE / "templates/setup.json.j2", config({"default_role": "viewer"})))
    assert s == {"team_name": "Muster GmbH", "default_role": "viewer",
                 "user_groups": ["havora-wiki-users"], "admin_groups": ["havora-wiki-admins"]}


def test_caddy():
    text = render(MODULE / "templates/proxy.caddy.j2", config())
    assert text.startswith("# Von havora verwaltet")
    assert "wiki.muster.de {" in text and "import havora-internal" in text
    assert "reverse_proxy unix//run/havora-proxy/wiki/outline.sock" in text
    assert "127.0.0.1" not in text and "havora-public" not in text
    assert "path /auth/oidc.callback" in text and "havora-wiki-users, havora-wiki-admins" in text
    assert "@wiki_off path /api/cron.* /api/cron/*" in text


# --- Quadlets -------------------------------------------------------------

def quadlet(path, cfg=None):
    text = render(path, cfg or config())
    q = configparser.ConfigParser(strict=False, interpolation=None)
    q.optionxform = str
    q.read_string(text)
    return text, q


@pytest.mark.parametrize("path", QUADLETS, ids=lambda p: p.stem)
def test_quadlet_rules(path):
    text, q = quadlet(path)
    c, s = q["Container"], q["Service"]
    assert c["ContainerName"] == path.stem and c["Pod"] == "havora-wiki.pod"
    assert c["Image"].startswith("registry.havora-it.de/havora-wiki/")
    # Linie (Minor), nie latest
    assert c["Image"].count(":") == 1 and c["Image"].rsplit(":", 1)[1].count(".") == 1
    assert c["ReadOnly"] == "true" and c["DropCapability"] == "all" and c["NoNewPrivileges"] == "true"
    assert c["User"] == "0:0" and c["LogDriver"] == "journald"
    assert "PublishPort" not in c and "Network" not in c
    assert c["Notify"] == "healthy" and c["HealthOnFailure"] == "kill" and c["HealthCmd"]
    assert c["AutoUpdate"] == "registry"
    assert s["Restart"] == "on-failure" and s["RestartSec"] == "10s"
    assert s["MemoryHigh"] and s["MemoryMax"]


def test_outline_quadlet():
    text, q = quadlet(MODULE / "quadlet/havora-wiki-outline.container")
    c = q["Container"]
    assert c["Image"] == "registry.havora-it.de/havora-wiki/outline:1.9"
    assert c["Exec"] == "/havora/start" and c["HealthCmd"] == "/havora/health"
    assert "Volume=%h/data:/var/lib/outline/data" in text
    assert "Volume=/run/havora-proxy/wiki:/run/havora-wiki-web" in text
    assert "EnvironmentFile=%h/outline.env" in text
    assert q["Unit"]["Requires"] == "havora-wiki-valkey.service"
    assert q["Unit"]["ConditionPathIsMountPoint"] == "%h/data"
    # Kein $ (systemd würde es ersetzen)
    assert "$" not in text


def test_pod_hosts():
    text = render(MODULE / "quadlet/havora-wiki.pod", config())
    assert "Network=pasta:--map-host-loopback,169.254.1.3" in text
    assert "AddHost=sso.muster.de:169.254.1.3" in text and "AddHost=mail.muster.de:169.254.1.3" in text
    assert "AddHost=updates.getoutline.com:127.0.0.1" in text
    assert "mail.muster.de" not in render(MODULE / "quadlet/havora-wiki.pod", config(mail=False))


def test_start_script():
    text = (MODULE / "lib/start").read_text()
    assert "sha256sum | cut -c1-64" in text and "unset HAVORA_WIKI_SECRET" in text
    assert "--port=/run/havora-wiki-web/outline.sock" in text and "--require /havora/sockperm.js" in text
    # gleicher Ableitungsweg wie lib/start: 64 Hex-Zeichen
    out = subprocess.run(["sh", "-c", "printf '%s' abc | sha256sum | cut -c1-64"], capture_output=True, text=True)
    assert len(out.stdout.strip()) == 64 and int(out.stdout.strip(), 16) >= 0


def test_tmpfiles_socket_dir():
    line = (ROOT / "share/tmpfiles/havora-wiki.conf").read_text().splitlines()[-1]
    assert line.split() == ["d", "/run/havora-proxy/wiki", "0750", "hv-wiki", "hv-proxy", "-"]


def test_testing_only_marker():
    control = (ROOT / "debian/control").read_text()
    assert "XB-Havora-Channel: testing" in control


# --- bin/status -----------------------------------------------------------

def run_status(tmp_path, state=None, unit="active", now="2026-12-04T12:10:00+00:00", sock=None):
    if state is not None:
        (tmp_path / "state.json").write_text(json.dumps(state))
    env = dict(os.environ, HAVORA_WIKI_STATE=str(tmp_path), HAVORA_WIKI_UNIT_STATE=unit, HAVORA_WIKI_NOW=now,
               HAVORA_WIKI_SOCKET=sock or str(tmp_path / "missing.sock"))
    done = subprocess.run([sys.executable, str(MODULE / "bin/status")], env=env, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@pytest.fixture
def outline_socket(tmp_path):
    """Kleiner HTTP-Server auf einem Unix-Socket: /_health → 200."""
    import socketserver
    import threading
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/_health" else 404)
            self.end_headers()
            self.wfile.write(b"OK")

        def log_message(self, *args):
            pass

    class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

        def get_request(self):
            request, _ = super().get_request()
            return request, ("local", 0)

    path = str(tmp_path / "outline.sock")
    try:
        server = Server(path, Handler)
    except PermissionError as e:
        # manche Test-Container (AppArmor) verbieten Unix-Sockets
        pytest.skip(f"Unix-Socket nicht erlaubt: {e}")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield path
    server.shutdown()
    server.server_close()


def test_status_unit_down(tmp_path):
    assert run_status(tmp_path, unit="failed").startswith('2 "Wiki" - havora-wiki-valkey.service nicht aktiv')


def test_status_no_socket(tmp_path):
    assert run_status(tmp_path).startswith('2 "Wiki" - Outline antwortet nicht')


def test_status_ok(tmp_path, outline_socket):
    state = {"time": "2026-12-04T12:00:00+00:00", "suspended": ["u1"], "directory": {"admins": 1},
             "outline": {"team": {"id": "t"}, "users": 3, "admins": 1}}
    out = run_status(tmp_path, state, sock=outline_socket)
    assert out.startswith('0 "Wiki" - Outline läuft, 3 Konten, 1 Admins aus dem AD, 1 gesperrt')


def test_status_warnings(tmp_path, outline_socket):
    assert run_status(tmp_path, sock=outline_socket).startswith('1 "Wiki" - Einrichtung noch nicht gelaufen')
    state = {"time": "2026-12-04T08:00:00+00:00", "directory": {"warning": "Gruppen fehlen im AD: x"},
             "error": "AD: kaputt"}
    out = run_status(tmp_path, state, sock=outline_socket)
    assert out.startswith('1 "Wiki" - Einrichtung: AD: kaputt; AD: Gruppen fehlen') and "über 2 h" in out


# --- bin/setup ------------------------------------------------------------

LDIF_GROUPS = """# record 1
dn: CN=havora-wiki-users,OU=Groups,OU=Havora,DC=ad,DC=muster,DC=de
sAMAccountName: havora-wiki-users

dn: CN=havora-wiki-admins,OU=Groups,OU=Havora,DC=ad,DC=muster,DC=de
sAMAccountName: havora-wiki-admins
"""


def fake_samba(tmp_path, users_ldif, admins_ldif, groups=LDIF_GROUPS, fail=False):
    """havora-samba-exec: Gruppen, dann Mitglieder je nach DN im Filter."""
    script = tmp_path / "samba-exec"
    (tmp_path / "groups.ldif").write_text(groups)
    (tmp_path / "users.ldif").write_text(users_ldif)
    (tmp_path / "admins.ldif").write_text(admins_ldif)
    script.write_text(f"""#!/bin/sh
{"echo kaputt >&2; exit 1" if fail else ""}
case "$4" in
	*objectClass=group*) cat {tmp_path}/groups.ldif ;;
	*CN=havora-wiki-admins*) cat {tmp_path}/admins.ldif ;;
	*) cat {tmp_path}/users.ldif ;;
esac
""")
    script.chmod(0o755)
    return script


def fake_exec(tmp_path, answer):
    """Statt podman exec: Eingabe sichern, feste Antwort ausgeben."""
    script = tmp_path / "exec"
    (tmp_path / "answer.json").write_text(json.dumps(answer))
    script.write_text(f"#!/bin/sh\ncat >{tmp_path}/input.json\ncat {tmp_path}/answer.json\n")
    script.chmod(0o755)
    return script


def run_setup(tmp_path, samba, answer, unit="active"):
    conf = tmp_path / "wiki-setup.json"
    conf.write_text(json.dumps({"team_name": "Muster GmbH", "default_role": "member",
                                "user_groups": ["havora-wiki-users"], "admin_groups": ["havora-wiki-admins"]}))
    state = tmp_path / "state"
    env = dict(os.environ, HAVORA_WIKI_SETUP=str(conf), HAVORA_WIKI_STATE=str(state),
               HAVORA_WIKI_EXEC=str(fake_exec(tmp_path, answer)), HAVORA_WIKI_UNIT_STATE=unit,
               HAVORA_SAMBA_EXEC=str(samba))
    done = subprocess.run([sys.executable, str(MODULE / "bin/setup")], env=env, capture_output=True, text=True)
    sent = json.loads((tmp_path / "input.json").read_text()) if (tmp_path / "input.json").exists() else None
    saved = json.loads((state / "state.json").read_text()) if (state / "state.json").exists() else None
    return done, sent, saved


USERS = """dn: CN=Anna,CN=Users,DC=ad
mail: Anna@muster.de
userAccountControl: 512

dn: CN=Gesperrt,CN=Users,DC=ad
mail: weg@muster.de
userAccountControl: 514

dn: CN=Ohne,CN=Users,DC=ad
userAccountControl: 512
"""
ADMINS = """dn: CN=Chef,CN=Users,DC=ad
mail:: Y2hlZkBtdXN0ZXIuZGU=
userAccountControl: 512
"""


def test_setup_roles_and_access(tmp_path):
    answer = {"team": {"id": "t1", "name": "Muster GmbH"}, "users": 4, "admins": 1, "suspended": ["u9"],
              "changed": ["user.suspended:x@muster.de"]}
    done, sent, saved = run_setup(tmp_path, fake_samba(tmp_path, USERS, ADMINS), answer)
    assert done.returncode == 0, done.stdout + done.stderr
    assert sent["admins"] == ["chef@muster.de"]
    # gesperrte AD-Konten und Konten ohne Mail zählen nicht
    assert sent["allowed"] == ["anna@muster.de", "chef@muster.de"]
    assert sent["team"] == {"name": "Muster GmbH", "default_role": "member"} and sent["suspended"] == []
    assert saved["suspended"] == ["u9"] and saved["outline"]["users"] == 4 and "error" not in saved
    # Folgelauf gibt die gemerkten Sperren mit
    _, sent, _ = run_setup(tmp_path, fake_samba(tmp_path, USERS, ADMINS), answer)
    assert sent["suspended"] == ["u9"]


def test_setup_missing_group_never_suspends(tmp_path):
    groups = LDIF_GROUPS.split("\n\n")[0] + "\n"    # nur havora-wiki-users
    answer = {"team": None, "users": 0, "admins": 0, "suspended": [], "changed": []}
    done, sent, saved = run_setup(tmp_path, fake_samba(tmp_path, USERS, ADMINS, groups=groups), answer)
    assert done.returncode == 0
    assert sent["allowed"] is None and sent["admins"] == []
    assert "havora-wiki-admins" in saved["directory"]["warning"]


def test_setup_ad_unreadable_keeps_roles(tmp_path):
    answer = {"team": {"id": "t1"}, "users": 2, "admins": 1, "suspended": [], "changed": []}
    done, sent, saved = run_setup(tmp_path, fake_samba(tmp_path, USERS, ADMINS, fail=True), answer)
    assert done.returncode == 1
    assert sent["admins"] is None and sent["allowed"] is None
    assert saved["error"].startswith("AD: ldbsearch")


def test_setup_waits_for_outline(tmp_path):
    done, sent, saved = run_setup(tmp_path, fake_samba(tmp_path, USERS, ADMINS), {}, unit="activating")
    assert done.returncode == 75 and sent is None and "nicht aktiv" in saved["error"]


def test_outline_setup_js_rules():
    """Die Regeln in lib/outline_setup.js, die nicht ohne Datenbank laufen."""
    js = (MODULE / "lib/outline_setup.js").read_text()
    assert "guestSignin: false" in js and "passkeysEnabled: false" in js
    assert '"suspendedAt" = now()' in js and "ours.has(user.id)" in js
    assert "DELETE FROM" not in js.upper()
    assert 'createRequire("/opt/outline/package.json")("pg")' in js


def test_proxy_url_quoting():
    # Passwort mit Sonderzeichen in der Datenbank-URL
    env = env_lines(render(MODULE / "templates/outline.env.j2", config()))
    user, rest = env["DATABASE_URL"].removeprefix("postgres://").split(":", 1)
    assert urllib.parse.unquote(rest.split("@169.254.1.3")[0]) == "Pw/x:1@"
