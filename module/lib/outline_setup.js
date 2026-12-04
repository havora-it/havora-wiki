// Einrichtung von Outline (bin/setup per podman exec -i im Container
// havora-wiki-outline, idempotent). Eingabe JSON auf stdin, Ausgabe eine
// JSON-Zeile auf stdout. Spricht die Datenbank über pg aus dem Image an
// (DATABASE_URL aus der Umgebung des Containers); Secrets gehen nie über
// die Kommandozeile.
//
// Eingabe:
//   team: {name, default_role}   Sollwerte des (einzigen) Teams
//   admins: [mail] | null        Mitglieder der Admin-Gruppen; null = AD
//                                nicht lesbar, Rollen bleiben
//   allowed: [mail] | null       Mitglieder aller Zugangsgruppen; null =
//                                AD nicht lesbar, Sperren bleiben
//   suspended: [id]              Konten, die havora gesperrt hat (nur
//                                diese gibt es wieder frei)
//
// Team (entsteht bei der ersten Anmeldung): Name, Standardrolle, keine
// Anmeldung per Mail-Link (guestSignin) und keine Passkeys: nur SSO.
// Konten: Admin genau für die Admin-Gruppen; wer in keiner Gruppe mehr
// ist, wird gesperrt (suspendedAt), Inhalte bleiben. Gelöscht wird nie.
"use strict";
const { createRequire } = require("module");
const { Client } = createRequire("/opt/outline/package.json")("pg");

function readStdin() {
  return new Promise((resolve, reject) => {
    let data = "";
    process.stdin.setEncoding("utf8");
    process.stdin.on("data", (chunk) => (data += chunk));
    process.stdin.on("end", () => resolve(data));
    process.stdin.on("error", reject);
  });
}

async function main() {
  const conf = JSON.parse(await readStdin());
  const client = new Client({ connectionString: process.env.DATABASE_URL, ssl: false });
  await client.connect();
  const result = { team: null, changed: [], users: 0, admins: 0, suspended: [], unsuspended: [] };
  try {
    await client.query("BEGIN");
    const teams = (await client.query(
      'SELECT id, name, "guestSignin", "passkeysEnabled", "defaultUserRole" FROM teams ' +
        'WHERE "deletedAt" IS NULL ORDER BY "createdAt"'
    )).rows;
    if (teams.length === 0) {
      // Noch niemand angemeldet: nichts einzurichten
      await client.query("COMMIT");
      console.log(JSON.stringify(result));
      return;
    }
    const team = teams[0];
    result.team = { id: team.id, name: conf.team.name };
    const want = {
      name: conf.team.name,
      guestSignin: false,
      passkeysEnabled: false,
      defaultUserRole: conf.team.default_role,
    };
    for (const [column, value] of Object.entries(want)) {
      if (team[column] !== value) {
        await client.query(`UPDATE teams SET "${column}" = $1, "updatedAt" = now() WHERE id = $2`, [value, team.id]);
        result.changed.push(`team.${column}`);
      }
    }
    const users = (await client.query(
      'SELECT id, lower(email) AS email, role, "suspendedAt" FROM users ' +
        'WHERE "teamId" = $1 AND "deletedAt" IS NULL',
      [team.id]
    )).rows;
    result.users = users.length;
    const admins = conf.admins === null ? null : new Set(conf.admins.map((m) => m.toLowerCase()));
    const allowed = conf.allowed === null ? null : new Set(conf.allowed.map((m) => m.toLowerCase()));
    const ours = new Set(conf.suspended || []);
    for (const user of users) {
      if (admins !== null) {
        let role = user.role;
        if (admins.has(user.email)) {
          role = "admin";
        } else if (user.role === "admin") {
          role = conf.team.default_role;
        }
        if (role !== user.role) {
          await client.query('UPDATE users SET role = $1, "updatedAt" = now() WHERE id = $2', [role, user.id]);
          result.changed.push(`user.role:${user.email}:${role}`);
          user.role = role;
        }
      }
      if (allowed !== null) {
        const inGroup = allowed.has(user.email) || (admins !== null && admins.has(user.email));
        if (!inGroup && !user.suspendedAt) {
          await client.query(
            'UPDATE users SET "suspendedAt" = now(), "suspendedById" = NULL, "updatedAt" = now() WHERE id = $1',
            [user.id]
          );
          ours.add(user.id);
          result.changed.push(`user.suspended:${user.email}`);
        } else if (inGroup && user.suspendedAt && ours.has(user.id)) {
          await client.query(
            'UPDATE users SET "suspendedAt" = NULL, "suspendedById" = NULL, "updatedAt" = now() WHERE id = $1',
            [user.id]
          );
          ours.delete(user.id);
          result.unsuspended.push(user.id);
          result.changed.push(`user.unsuspended:${user.email}`);
        }
      }
      if (user.role === "admin") {
        result.admins += 1;
      }
    }
    // Nur Konten, die es noch gibt
    const ids = new Set(users.map((u) => u.id));
    result.suspended = [...ours].filter((id) => ids.has(id)).sort();
    await client.query("COMMIT");
  } catch (err) {
    await client.query("ROLLBACK").catch(() => {});
    throw err;
  } finally {
    await client.end();
  }
  console.log(JSON.stringify(result));
}

main().catch((err) => {
  console.error(`outline_setup: ${err.message}`);
  process.exit(1);
});
