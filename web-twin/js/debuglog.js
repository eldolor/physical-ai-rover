// SPDX-License-Identifier: AGPL-3.0-only
// Copyright (C) 2026 Anshu Gaind
// web-twin/js/debuglog.js -- moved verbatim from web-twin/app.js (3.132 Stage 2B),
// dedented by the IIFE's two spaces, with `export` added. The rule a move
// follows is in app.js's banner. addressKind and scrubSecrets are new (3.399.D).

export const DEBUG_LOG_KEY = "vp_debug_log";
const DEBUG_LOG_MAX = 20;
export function pushDebugLog(entry) {
  try {
    const log = JSON.parse(localStorage.getItem(DEBUG_LOG_KEY) || "[]");
    log.push(Object.assign({ t: new Date().toISOString() }, entry));
    localStorage.setItem(DEBUG_LOG_KEY, JSON.stringify(log.slice(-DEBUG_LOG_MAX)));
  } catch (e) { /* best-effort -- never let logging itself throw */ }
}

// 3.399.D (review): what "Copy debug info" says about an address, and what it
// scrubs from its text. A copy is for a bug report, so it never carries a host
// name or address: a server is named by kind only. Null for no address.
export function addressKind(url) {
  let host;
  try { host = new URL(url).hostname.toLowerCase().replace(/^\[|\]$/g, ""); } catch (e) { return null; }
  if (!host) return null;
  if (host === "localhost" || /\.localhost$/.test(host) || /^127\./.test(host)
      || host === "::1" || host === "0.0.0.0") return "this machine";
  if (/^10\./.test(host) || /^192\.168\./.test(host) || /^172\.(1[6-9]|2\d|3[01])\./.test(host)
      || /^169\.254\./.test(host) || /^f[cd][0-9a-f]{0,2}:/.test(host) || /^fe80:/.test(host)
      || /\.(local|lan|home\.arpa)$/.test(host) || (host.indexOf(".") < 0 && host.indexOf(":") < 0)) {
    return "local network";
  }
  return "tunnel";
}
// Every URL loses its address (named by kind), its query and its fragment; a
// bare address left after that (an IPv4 with or without a port, a bracketed
// IPv6, a name with a port, or a .local, .lan, .ts.net or ngrok name) becomes
// "[address]"; an x-app-secret header's value and any secret=, code=, token=
// or key= value go. A value already scrubbed ("[access code]") is left as it
// is. A file name with a line number after a slash (a stack's
// "/app.js:5545") is not a host, nor a version after one ("Chrome/120.0.0.0").
const BARE_ADDRESS = new RegExp([
  "\\[[0-9a-f]*:[0-9a-f:.]*\\](?::\\d+)?",
  "(?<![\\w./])(?:\\d{1,3}\\.){3}\\d{1,3}(?::\\d+)?\\b",
  "\\b[a-z0-9-]+(?:\\.[a-z0-9-]+)*\\.(?:local|lan|ts\\.net|ngrok[a-z-]*\\.app|ngrok\\.io)\\b(?::\\d+)?",
  "(?<![\\w./-])[a-z][a-z0-9-]*(?:\\.[a-z0-9-]+)*:\\d{2,5}\\b",
].join("|"), "gi");
export function scrubSecrets(text) {
  return text
    .replace(/\b([a-z][a-z0-9+.-]*:\/\/[^\s"'\\/?#<>]+)([^\s"'\\?#<>]*)([?#][^\s"'\\<>]*)?/gi,
             function (m, origin, path, query) {
               return "[" + (addressKind(origin) || "address") + "]" + path + (query ? "?[removed]" : "");
             })
    .replace(BARE_ADDRESS, "[address]")
    .replace(/(x-app-secret(?:\\?["'])?\s*[:=]?\s*(?:\\?["'])?)(?!\[)[^\s"'\\,;&]+/gi, "$1[removed]")
    .replace(/([\w-]*(?:secret|code|token|key)=)(?!\[)[^\s"'\\&#,;]+/gi, "$1[removed]");
}
