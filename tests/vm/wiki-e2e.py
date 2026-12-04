"""E2E-Prüfungen für havora-wiki auf dem Testserver (als root).

Spricht Outline und Authelia über havora-proxy (HTTPS) an wie ein Browser:
WIKI_ADDR ist die Adresse, mit der verbunden wird (192.0.2.1 aus dem
Namespace "extern", 127.0.0.1 vom Server selbst), Name und SNI bleiben
wiki.<domain> bzw. sso.<domain>. TOTP-Secrets und AD-Passwörter in
/root/identity-e2e.json (identity-e2e.py aus freehold-identity). Die
Sitzungen der SSO-Anmeldung liegen in /root/wiki-e2e-<nutzer>.json (0600),
damit spätere Schritte sie weiter nutzen (Sperre greift auch für sie).
Datenbank-Abfragen per podman exec im Container (pg aus dem Image).

Aufruf: wiki-e2e.py <schritt> [optionen], Schritte siehe main().
Ausgaben ohne Passwörter und Tokens.
"""
import http.client
import importlib.util
import json
import os
import socket
import ssl
import subprocess
import sys
import time
import urllib.parse
import uuid
from pathlib import Path

ROOT_PEM = "/root/e2e-acme-root.pem"
ADDR = os.environ.get("WIKI_ADDR", "127.0.0.1")
USER = "hv-wiki"
CONTAINER = "havora-wiki-outline"

spec = importlib.util.spec_from_file_location("identity_e2e", "/root/identity-e2e.py")
identity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(identity)


def host(name):
    return f"{name}.{identity.domain()}"


def fail(text):
    print(f"FEHLER {text}")
    sys.exit(1)


class Connection(http.client.HTTPSConnection):
    """HTTPS zu ADDR mit SNI und Zertifikatsprüfung für den Namen (Wurzel der Test-CA)."""

    def connect(self):
        sock = socket.create_connection((ADDR, 443), timeout=self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class Browser:
    def __init__(self, cookies=None):
        self.cookies = dict(cookies or {})
        self.context = ssl.create_default_context(cafile=ROOT_PEM)

    def request(self, method, url, body=None, headers=None):
        u = urllib.parse.urlsplit(url)
        conn = Connection(u.hostname, 443, timeout=90, context=self.context)
        h = {"Accept": "application/json, text/html", "User-Agent": "havora-e2e"}
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        if body is not None and not isinstance(body, (bytes, str)):
            body = json.dumps(body)
            h["Content-Type"] = "application/json"
        h.update(headers or {})
        conn.request(method, u.path + (("?" + u.query) if u.query else ""), body=body, headers=h)
        response = conn.getresponse()
        data = response.read()
        for name, value in response.getheaders():
            if name.lower() == "set-cookie":
                key, _, rest = value.partition("=")
                val = rest.split(";", 1)[0]
                if val:
                    self.cookies[key] = val
                else:
                    self.cookies.pop(key, None)
        return response.status, {k.lower(): v for k, v in response.getheaders()}, data

    def json(self, method, url, body=None, expect=200, headers=None):
        status, _, data = self.request(method, url, body, headers)
        if status != expect:
            fail(f"{method} {url.split('?')[0]}: HTTP {status} {data[:300]!r}")
        return json.loads(data or b"{}")


def url(path):
    return f"https://{host('wiki')}{path}"


def session_file(user):
    return Path(f"/root/wiki-e2e-{user}.json")


def save_session(user, browser):
    path = session_file(user)
    path.write_text(json.dumps(browser.cookies))
    path.chmod(0o600)


def load_session(user):
    try:
        return Browser(json.loads(session_file(user).read_text()))
    except (OSError, ValueError):
        fail(f"keine Sitzung für {user} (erst Schritt sso)")


def api(browser, path, body=None, expect=200):
    """POST an die API von Outline mit der Sitzung (CSRF-Token aus dem Cookie)."""
    headers = {"x-csrf-token": browser.cookies.get("csrfToken", "")}
    status, _, data = browser.request("POST", url(f"/api/{path}"), body or {}, headers)
    if expect is not None and status != expect:
        fail(f"/api/{path}: HTTP {status}, erwartet {expect}: {data[:300]!r}")
    return status, json.loads(data or b"{}") if data[:1] in (b"{", b"[") else {}


def as_user(*cmd, stdin=None):
    uid = subprocess.run(["id", "-u", USER], capture_output=True, text=True, check=True).stdout.strip()
    return subprocess.run(["runuser", "-u", USER, "--", "env", f"XDG_RUNTIME_DIR=/run/user/{uid}",
                           f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus", *cmd],
                          input=stdin, capture_output=True, text=True, timeout=600, cwd="/")


DB_JS = """
const { Client } = require("module").createRequire("/opt/outline/package.json")("pg");
let input = ""; process.stdin.on("data", (c) => (input += c)); process.stdin.on("end", async () => {
  const q = JSON.parse(input); const c = new Client({ connectionString: process.env.DATABASE_URL, ssl: false });
  await c.connect(); const r = await c.query(q.sql, q.params || []); await c.end();
  console.log(JSON.stringify(r.rows));
});
"""


def db(sql, *params):
    done = as_user("podman", "exec", "-i", CONTAINER, "node", "-e", DB_JS,
                   stdin=json.dumps({"sql": sql, "params": list(params)}))
    if done.returncode != 0:
        fail(f"Datenbank: {(done.stderr or done.stdout)[-300:]}")
    return json.loads(done.stdout.strip().splitlines()[-1])


def mail_of(user):
    return f"{user}@{identity.domain()}".lower()


def authelia_login(browser, user):
    sso = f"https://{host('sso')}"
    password = identity.state()["users"][user]
    answer = browser.json("POST", f"{sso}/api/firstfactor",
                          {"username": user, "password": password, "keepMeLoggedIn": False})
    if answer.get("status") != "OK":
        fail(f"Authelia, erster Faktor: {answer}")
    answer = browser.json("POST", f"{sso}/api/secondfactor/totp",
                          {"token": identity.fresh_totp(identity.state()[f"totp_{user}"])})
    if answer.get("status") != "OK":
        fail(f"Authelia, TOTP: {answer}")


def oidc(user):
    """Wie der Browser: /auth/oidc, Authelia mit TOTP, Zustimmung, Rückleitung an Outline."""
    browser = Browser()
    status, headers, data = browser.request("GET", url("/auth/oidc"))
    location = headers.get("location", "")
    sso = f"https://{host('sso')}"
    if status not in (302, 303) or not location.startswith(sso) or "code_challenge=" not in location:
        fail(f"Outline leitet nicht mit PKCE an Authelia weiter: HTTP {status} {location[:200]} {data[:200]!r}")
    authelia_login(browser, user)
    for _ in range(10):
        if not location.startswith(sso):
            break
        u = urllib.parse.urlsplit(location)
        if "/consent" in u.path:
            flow = urllib.parse.parse_qs(u.query)["flow_id"][0]
            browser.json("GET", f"{sso}/api/oidc/consent?flow_id={flow}")
            answer = browser.json("POST", f"{sso}/api/oidc/consent",
                                  {"flow_id": flow, "client_id": "wiki", "consent": True, "pre_configure": True})
            location = answer["data"]["redirect_uri"]
            continue
        status, headers, data = browser.request("GET", location)
        if status not in (302, 303):
            fail(f"Authelia {u.path}: HTTP {status} {data[:200]!r}")
        location = headers["location"]
        if location.startswith("/"):
            location = sso + location
    callback = url("/auth/oidc.callback")
    if not location.startswith(callback):
        fail(f"keine Rückleitung an Outline: {location[:200]}")
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)
    if "error" in query:
        status, _, data = browser.request("GET", location)
        return browser, query, status
    status, headers, data = browser.request("GET", location)
    if status not in (302, 303):
        fail(f"Callback bei Outline: HTTP {status} {data[:300]!r}")
    if "accessToken" not in browser.cookies:
        fail(f"keine Sitzung nach dem Callback (Weiterleitung {headers.get('location', '')[:120]})")
    return browser, query, status


def team():
    rows = db('SELECT id, name, "guestSignin", "passkeysEnabled", "defaultUserRole" FROM teams '
              'WHERE "deletedAt" IS NULL')
    return rows[0] if rows else None


def user_row(user):
    rows = db('SELECT id, role, "suspendedAt" FROM users WHERE lower(email) = $1 AND "deletedAt" IS NULL',
              mail_of(user))
    return rows[0] if rows else None


# --- Schritte -------------------------------------------------------------

def step_sso(user):
    """Anmeldung per SSO (PKCE, TOTP); Outline legt das Konto an, auth.info nennt die Mailadresse."""
    t0 = time.time()
    browser, query, _ = oidc(user)
    if "error" in query:
        fail(f"Authelia lehnt ab: {query}")
    _, info = api(browser, "auth.info")
    email = ((info.get("data") or {}).get("user") or {}).get("email", "").lower()
    if email != mail_of(user):
        fail(f"angemeldet als {email!r}, erwartet {mail_of(user)}")
    save_session(user, browser)
    lang = ((info.get("data") or {}).get("user") or {}).get("language")
    print(f"OK {user} per SSO angemeldet ({ADDR}), Sprache {lang}, {time.time() - t0:.1f} s")


def step_denied(user):
    """Nicht in den Gruppen: Authelia lehnt ab, Caddy zeigt die Seite „Kein Zugang“, kein Konto."""
    _, query, status = oidc(user)
    if query.get("error") != ["access_denied"] or status != 403:
        fail(f"{user} nicht abgewiesen: {query} HTTP {status}")
    if user_row(user):
        fail(f"{user} hat trotzdem ein Konto in Outline")
    print(f"OK {user} abgewiesen (access_denied, Seite „Kein Zugang“ mit 403), kein Konto")


def step_team(name):
    """Nach bin/setup: Teamname, keine Anmeldung per Mail-Link, keine Passkeys; auth.config nur OIDC."""
    t = team()
    if not t:
        fail("kein Team in Outline")
    if t["name"] != name or t["guestSignin"] or t["passkeysEnabled"]:
        fail(f"Team falsch eingerichtet: {t}")
    status, data = api(Browser(), "auth.config", expect=200)
    providers = sorted(p.get("id") for p in (data.get("data") or {}).get("providers") or [])
    if providers != ["oidc"]:
        fail(f"Anmeldewege {providers}, erwartet nur oidc")
    print(f"OK Team {t['name']!r}: guestSignin aus, Passkeys aus, Anmeldewege {providers}")


def step_role(user, role):
    row = user_row(user)
    got = row["role"] if row else "-"
    if got != role:
        fail(f"{user}: Rolle {got}, erwartet {role}")
    print(f"OK {user}: Rolle {got}")


def step_document(user, word):
    """Dokument per API anlegen (Sitzung, CSRF), Volltextsuche findet es; Anhang landet im Dataset."""
    browser = load_session(user)
    _, cols = api(browser, "collections.list")
    collections = cols.get("data") or []
    if collections:
        collection = collections[0]["id"]
    else:
        _, col = api(browser, "collections.create", {"name": "E2E"})
        collection = col["data"]["id"]
    _, doc = api(browser, "documents.create", {"title": f"E2E {word}", "text": f"Inhalt {word} für die Suche",
                                               "collectionId": collection, "publish": True})
    doc_id = doc["data"]["id"]
    found = []
    for _ in range(10):
        _, res = api(browser, "documents.search", {"query": word})
        found = [r["document"]["id"] for r in res.get("data") or []]
        if doc_id in found:
            break
        time.sleep(2)
    if doc_id not in found:
        fail(f"Suche nach {word} findet das Dokument nicht ({found})")
    # Anhang: attachments.create, dann Upload an /api/files.create (lokaler Speicher)
    payload = f"Anhang {word}\n".encode()
    _, att = api(browser, "attachments.create", {"name": f"{word}.txt", "contentType": "text/plain",
                                                 "size": len(payload), "documentId": doc_id,
                                                 "preset": "documentAttachment"})
    form, upload = att["data"]["form"], att["data"]["uploadUrl"]
    boundary = uuid.uuid4().hex
    parts = []
    for key, value in form.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{word}.txt"\r\n'
                 f"Content-Type: text/plain\r\n\r\n".encode() + payload + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    status, _, data = browser.request("POST", url(upload) if upload.startswith("/") else upload, b"".join(parts),
                                      {"Content-Type": f"multipart/form-data; boundary={boundary}",
                                       "x-csrf-token": browser.cookies.get("csrfToken", "")})
    if status not in (200, 201, 204):
        fail(f"Upload {upload}: HTTP {status} {data[:200]!r}")
    hits = subprocess.run(["grep", "-rl", "--", f"Anhang {word}", "/srv/hv/wiki/data"], capture_output=True,
                          text=True).stdout.split()
    if not hits:
        fail("Anhang nicht im Dataset /srv/hv/wiki/data")
    print(f"OK Dokument {doc_id[:8]} angelegt und gefunden, Anhang in {hits[0]}")


def step_session(user, expect):
    """Sitzung von <user> gilt (ok) bzw. ist gesperrt (gesperrt)."""
    status, _ = api(load_session(user), "auth.info", expect=None)
    if (expect == "ok") != (status == 200):
        fail(f"{user}: auth.info HTTP {status}, erwartet {expect}")
    print(f"OK Sitzung von {user}: HTTP {status} ({expect})")


def step_suspended(user, expect):
    row = user_row(user)
    if not row:
        fail(f"{user} hat kein Konto")
    if bool(row["suspendedAt"]) != (expect == "ja"):
        fail(f"{user}: suspendedAt={row['suspendedAt']}, erwartet gesperrt={expect}")
    print(f"OK {user}: gesperrt={expect}")


def step_documents_kept(user):
    row = user_row(user)
    rows = db('SELECT count(*)::int AS n FROM documents WHERE "createdById" = $1 AND "deletedAt" IS NULL', row["id"])
    if rows[0]["n"] < 1:
        fail(f"keine Dokumente von {user} mehr")
    print(f"OK {rows[0]['n']} Dokumente von {user} vorhanden")


def step_reach(expect):
    status, _, _ = Browser().request("GET", url("/"))
    if str(status) != expect:
        fail(f"https://{host('wiki')}/ von {ADDR}: HTTP {status}, erwartet {expect}")
    print(f"OK https://{host('wiki')}/ von {ADDR}: HTTP {status}")


def step_branding():
    """Name und Branding von Outline bleiben sichtbar (Lizenz, Antwort Outline 2026-12-04)."""
    status, _, data = Browser().request("GET", url("/"))
    if status != 200 or b"Outline" not in data:
        fail(f"Startseite ohne „Outline“: HTTP {status}")
    print("OK Startseite nennt Outline")


def main():
    steps = {
        "sso": step_sso,
        "denied": step_denied,
        "team": step_team,
        "role": step_role,
        "document": step_document,
        "session": step_session,
        "suspended": step_suspended,
        "documents-kept": step_documents_kept,
        "reach": step_reach,
        "branding": step_branding,
    }
    if len(sys.argv) < 2 or sys.argv[1] not in steps:
        fail(f"Schritt fehlt: {', '.join(steps)}")
    steps[sys.argv[1]](*sys.argv[2:])


if __name__ == "__main__":
    main()
