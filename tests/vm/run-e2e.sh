#!/bin/sh
# Befehle für die Gegenseite werden bewusst lokal zusammengesetzt
# shellcheck disable=SC2029,SC2086
# E2E havora-wiki auf dem Proxmox der Sandbox (als root dort): frische VM
# mit bashclub OS aus der ISO, Minimalausstattung plus postgres, valkey und
# mail; Pakete aus havora-testing (apt über den apt-Cache), dazu das
# gebaute aus <eingabe>. Geprüft: Grundausstattung in einem apply, enable
# ohne Lizenzbestätigung abgewiesen, „havora module enable wiki --set
# wiki.license_accepted=true“, healthy, Socket statt Port, keine Verbindung
# nach außen (nft-Log mit UID), SSO mit TOTP, Nicht-Mitglied abgewiesen,
# nur OIDC als Anmeldeweg, Admins aus der AD-Gruppe, Dokument, Suche und
# Anhang, Offboarding (Sperre, Inhalte bleiben, Rückkehr), intern 200 /
# extern 403, Branding sichtbar, Status, Idempotenz, Speicher, Abschalten
# und wieder Einschalten ohne Datenverlust. Danach VM löschen.
#
# Aufruf: run-e2e.sh <eingabe> [--keep]
#   VMID, IP, MAC, PORT: Test-VM und Port des Antwortdatei-Servers
#   IMAGES=override: Images aus registry.havora-it.de/wiki-e2e/…
set -u
input=$(cd "$1" && pwd)
keep=${2:-}
vmid=${VMID:?}
ip=${IP:?}
mac=${MAC:?}
infra=10.91.0.20
domain=e2e.example.org
havora_apt=${HAVORA_APT:-http://192.168.221.6:8080/pulp/content/havora/testing}
apt_proxy=${APT_PROXY:-http://10.91.0.20:3142}
packages="havora-host havora-firewall havora-crowdsec havora-identity havora-proxy havora-vault havora-antivirus havora-postgres havora-valkey havora-mail"
failed=0
out=/tmp/e2e-wiki-$vmid
: >"$out-messung.txt"
ssh_opts="-o BatchMode=yes -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=5"
sut() { timeout 900 ssh $ssh_opts "root@$ip" "cd /; $*"; }
sut_long() { timeout 3600 ssh $ssh_opts "root@$ip" "cd /; $*"; }
infra() { timeout 300 ssh $ssh_opts "debian@$infra" "$@"; }
check() {
	name=$1
	shift
	if "$@" >"$out-check.txt" 2>&1; then
		echo "OK     $name"
		grep '^OK ' "$out-check.txt" | sed 's/^OK /       /'
	else
		echo "FEHLER $name"
		sed 's/^/       /' "$out-check.txt" | tail -15
		failed=$((failed + 1))
	fi
	grep '^MESSUNG ' "$out-check.txt" | sed 's/^MESSUNG //' >>"$out-messung.txt"
}
wait_sut() {
	sleep 15
	for _ in $(seq 60); do sut true 2>/dev/null && return 0; sleep 5; done
	return 1
}
mc() { sut "E2E_DOMAIN=$domain bash /root/e2e/checks.sh $*"; }
pc() { sut "E2E_DOMAIN=$domain bash /root/e2e/proxy-checks.sh $*"; }
fc() { sut "bash /root/e2e/full-checks.sh $*"; }
id_e2e() { sut "python3 /root/identity-e2e.py $*"; }
mail_loc() { sut "MAIL_ADDR=127.0.0.1 python3 /root/mail-e2e.py $*"; }
wk() { sut "WIKI_ADDR=127.0.0.1 python3 /root/wiki-e2e.py $*"; }
wk_ext() { sut "ip netns exec extern env WIKI_ADDR=192.0.2.1 python3 /root/wiki-e2e.py $*"; }
setup() { sut "systemctl start havora-wiki-setup.service; journalctl -q -u havora-wiki-setup.service -n 4 --no-pager | cut -c1-200 | tail -4; python3 -c 'import json; s=json.load(open(\"/var/lib/havora-wiki/state.json\")); assert not s.get(\"error\"), s; print(\"OK Einrichtung\", s.get(\"outline\"), s.get(\"changed\"))'"; }
idempotent() { sut "havora apply -n | grep -qx 'Keine Änderungen.'"; }
now() { sut "date +%s"; }
if [ "${IMAGES:-}" = override ]; then
	status_ok() { fc status "'Havora Wiederherstellung'" "'Havora Signaturprüfung'" "'Havora Mail DNS'" "$@"; }
else
	status_ok() { fc status "'Havora Wiederherstellung'" "'Havora Mail DNS'" "$@"; }
fi
memory() { fc memory "'$1'"; }
user_unit() { echo "systemctl --user -M hv-wiki@ $*"; }

echo "== VM $vmid ($ip) mit bashclub OS aus der ISO (${MEMORY:-16384} MiB RAM)"
MEMORY=${MEMORY:-16384} DISK=${DISK:-16} PORT=${PORT:?} sh "$input/bashclub-os-sut.sh" "$vmid" "$ip" "$mac" ||
	{ echo "Installation gescheitert"; exit 1; }
wait_sut || { echo "Testserver nicht erreichbar"; exit 1; }

thp=$(infra "sudo tang-show-keys" | head -1)
disk=$(sut "ls /dev/disk/by-id/ | grep -m1 'drive-scsi1$'")
sut "mkdir -p /root/e2e"
scp $ssh_opts -q "$input"/* "root@$ip:/root/e2e/"
sut "cd /root/e2e && cp crowdsec-apt-source.sh havora-thirdparty.asc identity-e2e.py smtp-sink.py mail-e2e.py wiki-e2e.py /root/"
sut "cat /root/e2e/staende.txt" | sed 's/^/       Stand: /'
check "Installer-Ersatz (rpool/hv, Tang, Test-Registry)" sut "sh /root/e2e/sut-prepare.sh /dev/disk/by-id/$disk http://$infra $thp $infra"
check "Paketquellen: havora-testing ($havora_apt), apt.bashclub.org testing" sut "APT_PROXY=$apt_proxy sh /root/e2e/quelle.sh $havora_apt"
check "Testnetz: Pebble, Knot, Namespaces extern und lan" mc testnetz
check "Testnetz: DNSSEC für $domain (Knot)" sut "E2E_DOMAIN=$domain bash /root/e2e/e2e-extra.sh testnetz2"
sut "sed 's/__TANG_THP__/$thp/' /root/e2e/havora.yaml >/root/havora.yaml"
check "Antwortdatei mit Wurzel der ACME-CA" mc antwortdatei
debs=$(cd "$input" && for f in ./*.deb; do basename "$f" _all.deb; done | xargs)
check "Pakete aus havora-testing und gebaute ($debs)" \
	sut_long "DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -qq -y $packages /root/e2e/*.deb"
sut "dpkg-query -W 'havora-*' podman" | sed 's/^/       Stand: /'
check "Test-Images havora-wiki/* (${IMAGES:-veröffentlicht})" sut "sh /root/e2e/images.sh ${IMAGES:-}"
[ "$failed" -eq 0 ] || { echo "== Abbruch: Aufbau gescheitert ($failed Fehler)"; exit 1; }

echo "== Grundausstattung in einem apply"
check "havora apply (ohne wiki)" sut_long "havora apply >/root/apply.txt 2>&1; rc=\$?; grep -v '^  ' /root/apply.txt | tail -6; test \$rc = 0"
check "Alle Container healthy (≤ 10 min)" fc wait-healthy "$(now)" 600
check "Zertifikat *.$domain von der ACME-CA" pc zertifikat
check "Wurzel der Test-CA im Host, Dienste neu gestartet, certsync" sut "cp /root/e2e-acme-root.pem /usr/local/share/ca-certificates/e2e-acme.crt && update-ca-certificates >/dev/null && systemctl --user -M hv-identity@ restart havora-identity-authelia.service && havora-mail certsync && test ! -e /srv/hv/mail/tls/placeholder"
check "Alle Container healthy nach dem Neustart" fc wait-healthy "$(now)" 600
mc smtp >/dev/null 2>&1
check "Mail: Soll-Records per RFC 2136 in Knot (Testaufbau)" mail_loc dns-publish "$domain"
check "Speicher vor dem Wiki" memory "vor wiki"

echo "== Mitschnitt neuer Verbindungen nach außen (mit UID im Log)"
# hv-wiki gibt es erst mit enable: alle Nicht-root-Prozesse loggen (UID im
# Log), ausgewertet wird am Ende nur die UID von hv-wiki. Nicht nach außen:
# Loopback, Sandbox (Registry, apt-Cache), WireGuard, Testnetze
check "nft-Tabelle e2e_egress (Log mit UID)" sut "nft -f - <<'NFT'
table inet e2e_egress {
	chain output {
		type filter hook output priority 0; policy accept;
		meta skuid != 0 ip daddr != { 127.0.0.0/8, 10.91.0.0/24, 10.77.0.0/24, 172.31.99.0/24, 192.0.2.0/24, 169.254.0.0/16 } ct state new log prefix \"e2e-out \" flags skuid
		meta skuid != 0 ip6 daddr != { ::1, 2001:db8:e2e::/64, fe80::/10 } ct state new log prefix \"e2e-out6 \" flags skuid
	}
}
NFT
nft list table inet e2e_egress | grep -c 'log prefix' | grep -qx 2"

echo "== Lizenzbestätigung und havora module enable wiki"
check "enable ohne wiki.license_accepted abgewiesen (Pflichtfeld), Antwortdatei unverändert" sut "! havora module enable wiki --no-input >/root/enable-ohne.txt 2>&1 && grep -q 'license_accepted' /root/enable-ohne.txt && ! grep -q '^wiki:' /var/lib/havora/havora.yaml && ! systemctl --user -M hv-wiki@ is-active havora-wiki-outline.service >/dev/null 2>&1 && grep -m2 'license_accepted' /root/enable-ohne.txt | sed 's/^/OK /'"
t0=$(date +%s)
check "havora module enable wiki --set wiki.license_accepted=true (ein Lauf mit apply)" sut_long "havora module enable wiki --no-input --set wiki.license_accepted=true >/root/enable.txt 2>&1; rc=\$?; grep -v '^  ' /root/enable.txt | tail -8; test \$rc = 0 && python3 -c 'import yaml; assert yaml.safe_load(open(\"/var/lib/havora/havora.yaml\"))[\"wiki\"][\"license_accepted\"] is True; print(\"OK wiki.license_accepted: true in der Antwortdatei\")'"
echo "MESSUNG Dauer von module enable wiki (mit Image ~1,1 GB): $(($(date +%s) - t0)) s" >>"$out-messung.txt"
# havora check gibt es nicht (nur validate, ohne Hinweise); havora status zeigt die notices der Module
check "Lizenzhinweis in havora status (notice wiki)" sut "havora status >/root/status-hinweis.txt 2>&1; grep -q 'Business Source License 1.1' /root/status-hinweis.txt && echo 'OK Hinweis erscheint'"
check "Alle Container healthy (≤ 15 min)" fc wait-healthy "$(now)" 900
# Diagnose (kein Prüfschritt): Zustand und Journal der Wiki-Units
sut "for u in pod valkey outline; do n=havora-wiki-\$u.service; printf '%s %s\\n' \$n \"\$(systemctl --user -M hv-wiki@ is-active \$n)\"; done; journalctl -q --no-pager -t wiki-outline -n 30 | cut -c1-220" 2>&1 | sed 's/^/       Diagnose: /'
check "Datasets wiki, wiki/data (1M); outline.env und valkey.conf 0600 hv-wiki" sut "zfs get -H -o value recordsize rpool/hv/wiki/data | grep -qx 1M && for f in outline.env valkey.conf; do test \"\$(stat -c '%a %U' /srv/hv/wiki/\$f)\" = '600 hv-wiki' || exit 1; done"
check "Socket /run/havora-proxy/wiki/outline.sock (0750 hv-wiki:hv-proxy, Socket 666), kein Port 3000" sut "test \"\$(stat -c '%a %U %G' /run/havora-proxy/wiki)\" = '750 hv-wiki hv-proxy' && test -S /run/havora-proxy/wiki/outline.sock && test \"\$(stat -c '%a' /run/havora-proxy/wiki/outline.sock)\" = 666 && ! ss -Htln | awk '{print \$4}' | grep -qE ':3000\$'"
check "Socket: nobody abgewiesen, Caddy (hv-proxy) erreicht Outline" sut "p='import socket,sys; s=socket.socket(socket.AF_UNIX); s.connect(sys.argv[1])'; ! runuser -u nobody -- python3 -c \"\$p\" /run/havora-proxy/wiki/outline.sock 2>/dev/null && runuser -u hv-proxy -- python3 -c \"\$p\" /run/havora-proxy/wiki/outline.sock"
check "Valkey nur im Laufzeitverzeichnis von hv-wiki (0700)" sut "d=/run/user/\$(id -u hv-wiki)/havora-wiki; test -S \$d/valkey.sock && test \"\$(stat -c '%a' /run/user/\$(id -u hv-wiki))\" = 700"
check "OIDC-Client wiki in Authelia: vertraulich, client_secret_post, nur die Wiki-Gruppen" sut "python3 -c 'import yaml,sys; c=yaml.safe_load(open(sys.argv[1]))[\"identity_providers\"][\"oidc\"][\"clients\"]; t=[x for x in c if x[\"client_id\"]==\"wiki\"][0]; assert not t.get(\"public\") and t[\"token_endpoint_auth_method\"] == \"client_secret_post\", t; print(\"OK\", t[\"authorization_policy\"])' /srv/hv/identity/authelia/configuration.yml"
check "Datenbank wiki mit uuid-ossp, unaccent, pg_trgm" sut "WIKI_ADDR=127.0.0.1 python3 -c 'import importlib.util as u; s=u.spec_from_file_location(\"w\",\"/root/wiki-e2e.py\"); w=u.module_from_spec(s); s.loader.exec_module(w); e=sorted(r[\"extname\"] for r in w.db(\"SELECT extname FROM pg_extension\")); assert {\"uuid-ossp\",\"unaccent\",\"pg_trgm\"} <= set(e), e; print(\"OK\", e)'"
check "Einrichtung vor der ersten Anmeldung (noch kein Team)" setup

echo "== Anmeldung per SSO, Rollen aus dem AD"
check "AD-Nutzer e2e-anna, e2e-bert, mit Mailadresse" id_e2e users
check "Alle Container healthy vor den SSO-Schritten" fc wait-healthy "$(now)" 600
check "TOTP für e2e-anna (Code per Mail an den Test-SMTP)" sh -c "ssh $ssh_opts root@$ip 'python3 /root/identity-e2e.py totp' || { sleep 30; ssh $ssh_opts root@$ip 'python3 /root/identity-e2e.py totp'; }"
check "TOTP für e2e-bert" sh -c "ssh $ssh_opts root@$ip 'python3 /root/identity-e2e.py totp-bert' || { sleep 30; ssh $ssh_opts root@$ip 'python3 /root/identity-e2e.py totp-bert'; }"
check "Gruppen havora-wiki-users/-admins im AD (havora-identity), admin.test Mitglied" sut "samba-tool group listmembers havora-wiki-users | grep -qx admin.test && samba-tool group listmembers havora-wiki-admins | grep -qx admin.test && echo 'OK beide Gruppen mit admin.test'"
check "e2e-anna in havora-wiki-users" sut "samba-tool group addmembers havora-wiki-users e2e-anna"
check "e2e-anna: erste Anmeldung per SSO (PKCE, TOTP), Konto entsteht" wk sso e2e-anna
check "Einrichtung: Team, Mail-Link und Passkeys aus, Rollen aus dem AD" setup
check "Team eingerichtet, Anmeldeweg nur OIDC" wk team "'E2E Wiki'"
check "e2e-anna: Rolle member (erstes Konto wäre bei Outline Admin, Admins kommen aus dem AD)" wk role e2e-anna member
check "e2e-anna in havora-wiki-admins → Admin" sut "samba-tool group addmembers havora-wiki-admins e2e-anna && systemctl start havora-wiki-setup.service && WIKI_ADDR=127.0.0.1 python3 /root/wiki-e2e.py role e2e-anna admin"
check "e2e-anna aus havora-wiki-admins → wieder member" sut "samba-tool group removemembers havora-wiki-admins e2e-anna && systemctl start havora-wiki-setup.service && WIKI_ADDR=127.0.0.1 python3 /root/wiki-e2e.py role e2e-anna member"
check "e2e-bert (keine Gruppe): abgewiesen, kein Konto" wk denied e2e-bert

echo "== Inhalte"
word="Wiki$(date +%s)"
check "Dokument per API, Volltextsuche, Anhang im Dataset wiki/data" wk document e2e-anna "$word"
check "Name und Branding von Outline sichtbar" wk branding

echo "== Offboarding (Gruppe weg → Sperre, Inhalte bleiben)"
check "e2e-anna aus havora-wiki-users, Abgleich" sut "samba-tool group removemembers havora-wiki-users e2e-anna && systemctl start havora-wiki-setup.service"
check "e2e-anna gesperrt" wk suspended e2e-anna ja
check "Sitzung von e2e-anna gilt nicht mehr" wk session e2e-anna gesperrt
check "Dokumente von e2e-anna bleiben" wk documents-kept e2e-anna
check "e2e-anna zurück in havora-wiki-users → Sperre aufgehoben" sut "samba-tool group addmembers havora-wiki-users e2e-anna && systemctl start havora-wiki-setup.service && WIKI_ADDR=127.0.0.1 python3 /root/wiki-e2e.py suspended e2e-anna nein"

echo "== Erreichbarkeit (exposure wiki.web, nur intern)"
check "Vom Server selbst: HTTP 200" wk reach 200
check "Von außen (192.0.2.0/24): HTTP 403" wk_ext reach 403

echo "== Keine Verbindungen nach außen, Status, Idempotenz, Speicher"
check "Keine neue Verbindung von hv-wiki nach außen (Log mit UID)" sut "u=\$(id -u hv-wiki); journalctl -k -q --no-pager -g 'e2e-out' >/root/egress.txt; echo \"Zeilen gesamt: \$(wc -l </root/egress.txt), andere UIDs: \$(grep -v \"UID=\$u \" /root/egress.txt | grep -o 'UID=[0-9]*' | sort | uniq -c | tr '\\n' ' ')\"; grep \"UID=\$u \" /root/egress.txt | tail -5; ! grep -q \"UID=\$u \" /root/egress.txt && echo 'OK keine Verbindung von hv-wiki außer zu Loopback, Sandbox-Registry und Testnetzen'"
check "Status: Havora Wiki OK" sut "/usr/lib/check_mk_agent/local/havora | grep '\"Havora Wiki\"' | tee /dev/stderr | grep -q '^0 '"
check "Status ohne WARN/CRIT (außer Wiederherstellung${IMAGES:+, Signaturprüfung bei override})" status_ok
check "Idempotenz: apply -n leer" idempotent
check "Idempotenz: Einrichtung ohne Änderung" sut "systemctl start havora-wiki-setup.service && python3 -c 'import json; s=json.load(open(\"/var/lib/havora-wiki/state.json\")); assert s[\"changed\"] == [], s[\"changed\"]; print(\"OK Einrichtung ohne Änderung\")'"
check "Speicher nach den Prüfungen" memory "nach wiki"
sut "for u in valkey outline; do printf '%s ' \$u; $(user_unit show -P MemoryPeak havora-wiki-\$u.service); done" | sed 's/^/       MemoryPeak: /'

echo "== Abschalten und wieder Einschalten ohne Datenverlust"
check "havora module disable wiki: Units gestoppt, Daten und Datenbank bleiben" sut_long "havora module disable wiki >/root/disable.txt 2>&1; rc=\$?; grep -v '^  ' /root/disable.txt | tail -4; test \$rc = 0 && ! systemctl --user -M hv-wiki@ is-active havora-wiki-outline.service >/dev/null 2>&1; zfs list -H -o name rpool/hv/wiki/data >/dev/null && grep -rlq Anhang /srv/hv/wiki/data && echo 'OK Dataset und Anhänge vorhanden'"
check "havora module enable wiki erneut (Lizenzfeld bleibt in der Antwortdatei)" sut_long "havora module enable wiki --no-input >/root/enable2.txt 2>&1; rc=\$?; grep -v '^  ' /root/enable2.txt | tail -4; test \$rc = 0"
check "Alle Container healthy nach dem erneuten Einschalten" fc wait-healthy "$(now)" 900
check "Dokumente von e2e-anna nach dem erneuten Einschalten vorhanden" wk documents-kept e2e-anna
check "Sitzung von e2e-anna gilt weiter" wk session e2e-anna ok

sut "cat /root/speicher.tsv" >"$out-speicher.tsv" 2>/dev/null
if [ "$keep" != --keep ]; then
	qm stop "$vmid" >/dev/null 2>&1
	qm destroy "$vmid" --purge >/dev/null
	echo "== VM $vmid gelöscht"
fi
echo "== Messwerte"
sed 's/^/       /' "$out-messung.txt"
grep -E 'wiki|gesamt|vor|nach' "$out-speicher.tsv" 2>/dev/null | sed 's/^/       Speicher: /'
echo "== Ergebnis: $failed Fehler"
[ "$failed" -eq 0 ]
