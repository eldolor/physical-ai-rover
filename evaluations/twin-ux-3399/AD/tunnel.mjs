// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// 3.399.AD: a stand-in for ngrok's edge, on this machine: TLS in front of service/tunnel/proxy.py.
//   node tunnel.mjs PORT UPSTREAM_PORT KEY CERT h2|h1
// h2: HTTP/2, 100 streams at once (Node's figure; ngrok's own is not known). h1: HTTP/1.1.
import fs from "node:fs";
import http from "node:http";
import http2 from "node:http2";
import https from "node:https";

const [port, up, key, cert, kind] = process.argv.slice(2);
const tls = { key: fs.readFileSync(key), cert: fs.readFileSync(cert) };
const agent = new http.Agent({ keepAlive: true, maxSockets: 200 });
function pass(req, res) {
  const headers = Object.fromEntries(Object.entries(req.headers).filter(([k]) => !k.startsWith(":") && k !== "host"));
  const out = http.request({ host: "127.0.0.1", port: up, method: req.method, path: req.url, headers, agent }, (r) => {
    const h = { ...r.headers };
    for (const k of ["connection", "keep-alive", "transfer-encoding"]) delete h[k];
    res.writeHead(r.statusCode, h);
    r.pipe(res);
  });
  out.on("error", () => { if (!res.headersSent) res.writeHead(502); res.end(); });
  res.on("close", () => { if (!res.writableEnded) out.destroy(); });
  req.pipe(out);
}
const server = kind === "h2"
  ? http2.createSecureServer({ ...tls, settings: { maxConcurrentStreams: 100 } }, pass)
  : https.createServer(tls, pass);
server.listen(Number(port), "127.0.0.1", () => console.log("up"));
