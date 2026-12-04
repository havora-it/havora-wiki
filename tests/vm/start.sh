#!/bin/sh
# VM-E2E havora-wiki auf pvebuild: VMID 9272 (Bereich 9270–9299), eine
# Test-VM über die gemeinsame Sperre /run/havora-e2e-vm.lock, Platten auf
# dem ZFS-Speicher e2e. Start nur, wenn der Thin-Pool (pve/data) höchstens
# 90 % voll ist, Abbruch ab 91 %; gewartet wird höchstens 8 h (pve-run.sh
# aus dem Chat-E2E, VM wird immer gelöscht). Vorher baut bau.sh das Paket
# und legt die Images in die Test-Registry.
# Aufruf auf pvebuild: sh /root/wiki-e2e/start.sh [lauf]
# Ergebnis: /root/wiki-e2e/<lauf>-ergebnis.txt, Log <lauf>.log, Ende <lauf>-fertig.txt
set -u
cd /root/wiki-e2e || exit 1
lauf=${1:-lauf1}
rm -f "$lauf-fertig.txt"
if ! timeout 3600 sh eingabe/bau.sh eingabe >"$lauf-bau.log" 2>&1; then
	echo "FEHLER Bau (Paket/Images, $lauf-bau.log)" >"$lauf-ergebnis.txt"
	echo "fertig $(date +%H:%M) (Bau gescheitert)" >"$lauf-fertig.txt"
	exit 1
fi
cp eingabe/run-e2e.sh .
STORAGE=e2e POOL_START=90 POOL_ABORT=91 VMID=9272 IP=10.91.0.172 MAC=52:54:00:91:02:72 PORT=8172 IMAGES=override \
	timeout 36000 sh pve-run.sh "$lauf"
echo "fertig $(date +%H:%M)" >"$lauf-fertig.txt"
