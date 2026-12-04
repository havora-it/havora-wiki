#!/bin/sh
# Lint, Tests, Paketbau und Installationstest in Debian (als root, verändert
# das System: nur in einem Wegwerf-Container). Aufruf aus
# tests/run-in-container.sh (podman) oder direkt im CI-Container.
# $1: Quellverzeichnis (Standard: dieses Repo)
set -eu
src=$(cd "${1:-$(dirname "$0")/..}" && pwd)
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -qq -y --no-install-recommends \
	build-essential shellcheck pyflakes3 gitleaks python3-pytest python3-jinja2 python3-jsonschema \
	python3-yaml debhelper devscripts lintian fakeroot nodejs git ca-certificates >/dev/null
cp -a "$src" /build && cd /build
sh tests/lint.sh
# JavaScript nur auf Syntax (Outline läuft erst im Image)
for f in module/lib/*.js; do node --check "$f"; done
python3 -m pytest -q -p no:cacheprovider tests
dpkg-buildpackage -us -uc -b >/dev/null
lintian --fail-on error,warning ../havora-wiki_*.deb
# Nur havora-testing: das Feld muss im Binärpaket stehen (freehold-ci publish)
test "$(dpkg-deb -f ../havora-wiki_*.deb Havora-Channel)" = testing
# Platzhalter für die Abhängigkeiten (eigene Repos) und podman (der
# Installationstest startet keinen Container); Version aus debian/control
for p in havora-core havora-identity havora-host havora-postgres havora-proxy podman; do
	v=$(sed -n "s/.*$p (>= \([^)]*\)).*/\1/p" debian/control | head -n1)
	mkdir -p /tmp/$p/DEBIAN
	printf "Package: %s\nVersion: %s\nArchitecture: all\nMaintainer: Test <test@example.org>\nDescription: Platzhalter\n" $p "${v:-0.0.0}" > /tmp/$p/DEBIAN/control
	dpkg-deb -b /tmp/$p /tmp/$p.deb >/dev/null
done
DEBIAN_FRONTEND=noninteractive apt-get install -qq -y /tmp/havora-core.deb /tmp/havora-identity.deb /tmp/havora-host.deb \
	/tmp/havora-postgres.deb /tmp/havora-proxy.deb /tmp/podman.deb >/dev/null
DEBIAN_FRONTEND=noninteractive apt-get install -qq -y ../havora-wiki_*.deb >/dev/null
for f in module.yaml schema.json quadlet/havora-wiki.pod quadlet/havora-wiki-outline.container \
	quadlet/havora-wiki-valkey.container templates/outline.env.j2 templates/valkey.conf.j2 \
	templates/setup.json.j2 templates/proxy.caddy.j2 lib/outline_setup.js lib/sockperm.js; do
	test -f "/usr/share/havora/modules/wiki/$f"
done
for f in bin/status bin/setup lib/start lib/health; do
	test -x "/usr/share/havora/modules/wiki/$f"
done
test -f /usr/lib/tmpfiles.d/havora-wiki.conf
test -f /usr/lib/systemd/system/havora-wiki-rundir.service
test -f /usr/lib/systemd/system/havora-wiki-setup.timer
echo "Installationstest OK"
