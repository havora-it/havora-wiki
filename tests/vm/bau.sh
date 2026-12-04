#!/bin/sh
# Auf dem Testhost (pvebuild, root): havora-wiki aus
# <eingabe>/src-havora-wiki.tar in debian:trixie bauen und das Paket nach
# <eingabe> legen; dazu die Images aus den Digests von freehold-images
# unsigniert in die Test-Registry (IMAGES=override in run-e2e.sh). Begrenzt
# mit timeout; der Bau-Container wird entfernt.
#
# Aufruf: bau.sh <eingabe> [registry]   (registry Standard 10.91.0.20)
set -eu
in=$(cd "$1" && pwd)
registry=${2:-10.91.0.20}
work=$(mktemp -d)
trap 'rm -rf "${work:?}"' EXIT
mkdir -p "$work/src" "$work/out"
tar -x -C "$work/src" -f "$in/src-havora-wiki.tar"
timeout 1200 podman run --rm --name wiki-bau --memory 2g --pids-limit 500 --security-opt label=disable \
	-v "$work/src:/src:ro" -v "$work/out:/out" docker.io/library/debian:trixie sh -c '
	set -e
	apt-get update -qq >/dev/null
	DEBIAN_FRONTEND=noninteractive apt-get install -qq -y --no-install-recommends build-essential debhelper fakeroot >/dev/null
	cp -a /src /b && cd /b && dpkg-buildpackage -us -uc -b >/tmp/bau.log 2>&1 || { tail -20 /tmp/bau.log; exit 1; }; cp ../*.deb /out/'
cp "$work/out"/*.deb "$in/"
# Images: unverändert per Digest (wie freehold-images), Ziel wiki-e2e/…
copy() {
	timeout 1800 skopeo copy -q --all --dest-tls-verify=false "docker://$1" "docker://$registry/wiki-e2e/$2"
	echo "$2 <- $1"
}
copy docker.io/outlinewiki/outline@sha256:32d76719c378931dd65d93945930ca380d8376a0337d98a991fcc12b266f33cf havora-wiki/outline:1.9
copy docker.io/valkey/valkey@sha256:3ab0eca823ebbf0fe352476ebac330ac9e5f14b592b9a954eab296d341e81b0e havora-wiki/valkey:9.1
ls "$in"/*.deb
