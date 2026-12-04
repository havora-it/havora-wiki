// Per NODE_OPTIONS=--require geladen (lib/start, auch in den Workern von
// throng): Lauscht ein Server auf einem Unix-Socket, bekommt dieser 0666.
// Eine umask dafür würde auch Verzeichnisse und Anhänge betreffen. Den
// Zugriff regelt das Verzeichnis /run/havora-proxy/wiki (0750
// hv-wiki:hv-proxy, ADR 0037).
"use strict";
const fs = require("fs");
const net = require("net");
const listen = net.Server.prototype.listen;
net.Server.prototype.listen = function (...args) {
  const target = typeof args[0] === "string" ? args[0] : args[0] && args[0].path;
  if (typeof target === "string" && target.startsWith("/")) {
    this.once("listening", () => {
      try {
        fs.chmodSync(target, 0o666);
      } catch (err) {
        console.error(`sockperm: ${target}: ${err.message}`);
      }
    });
  }
  return listen.apply(this, args);
};
