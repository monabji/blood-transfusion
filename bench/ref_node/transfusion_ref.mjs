#!/usr/bin/env node
/**
 * transfusion_ref.mjs — Stdlib-only Node.js ESM reference implementation of TRANSFUSION.
 *
 * Implements Blood's exact 5 compression passes, thresholds, heuristics, session
 * fingerprinting, explicit-range escape hatches, sensitive-path & credential guards,
 * transcript-local `:b<hash8>` base-hash binding, and prefix-stable in-memory LRU.
 *
 * CLI:
 *   node bench/ref_node/transfusion_ref.mjs \
 *     --corpus <path.jsonl> \
 *     --mode <passthrough|safe|balanced|aggressive> \
 *     --iters <N> \
 *     --warmup <N> \
 *     --out <json_path>
 */

import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { fileURLToPath } from "node:url";

export const PIPELINE_PASS_VER = 1;
const MYERS_MAX_D = 256;
const DIFF_CONTEXT = 3;
const TOOLS_POLICY_KEY = "__session_tools_policy__";
const MAX_USER_PROMPT_BYTES = 16384;
const MAX_ERROR_TEXT_BYTES = 8192;
const MAX_TOOL_ARGS_BYTES = 4096;
const MAX_PERSIST_BLOCK_BYTES = 4194304;
const REMINDER_OPEN = "<system-reminder>";
const REMINDER_CLOSE = "</system-reminder>";
const MAX_CANON_JSON_DEPTH = 64;
const MAX_TOOLS_JSON_DEPTH = 64;
const TOOL_TOP_DESC_CAP = 100;
const TOOL_PROP_DESC_CAP = 50;
const MAX_WIRE_JSON_DEPTH = 128;
const MAX_TEMPLATE_DEPTH = 64;
const DEFAULT_LRU_CAP = 16384;
const BILLING_HEADER_PREFIX = Buffer.from("x-anthropic-billing-header:");
const FNV_OFFSET_64 = 14695981039346656037n;
const FNV_PRIME_64 = 1099511628211n;
const MASK_64 = 0xffffffffffffffffn;

// ---------------------------------------------------------------------------
// Utility helpers
// ---------------------------------------------------------------------------

function sha256Hex(buf) {
  return crypto.createHash("sha256").update(buf).digest("hex");
}

function shortHash8(hex) {
  return hex.length <= 8 ? hex : hex.slice(0, 8);
}

function sha256Short8(buf) {
  return sha256Hex(buf).slice(0, 8);
}

function u64LeBytes(v) {
  const b = Buffer.allocUnsafe(8);
  b.writeBigUInt64LE(BigInt(v));
  return b;
}

function updateFramed(h, tag, data) {
  const tagBuf = Buffer.isBuffer(tag) ? tag : Buffer.from(tag, "utf8");
  const dataBuf = Buffer.isBuffer(data) ? data : Buffer.from(data, "utf8");
  h.update(u64LeBytes(tagBuf.length));
  h.update(tagBuf);
  h.update(u64LeBytes(dataBuf.length));
  h.update(dataBuf);
}

function fnv1a64(buf, start = 0, end = buf.length) {
  let h = FNV_OFFSET_64;
  for (let i = start; i < end; i++) {
    h ^= BigInt(buf[i]);
    h = (h * FNV_PRIME_64) & MASK_64;
  }
  return h;
}

function fnv1a64AsciiLower(buf, start = 0, end = buf.length) {
  let h = FNV_OFFSET_64;
  for (let i = start; i < end; i++) {
    let c = buf[i];
    if (c >= 65 && c <= 90) c += 32;
    h ^= BigInt(c);
    h = (h * FNV_PRIME_64) & MASK_64;
  }
  return h;
}

function asciiLowerStr(s) {
  let out = "";
  for (let i = 0; i < s.length; i++) {
    const code = s.charCodeAt(i);
    out += code >= 65 && code <= 90 ? String.fromCharCode(code + 32) : s[i];
  }
  return out;
}

function utf8FloorBoundary(buf, maxBytes) {
  let e = maxBytes < buf.length ? maxBytes : buf.length;
  if (e === buf.length) return e;
  while (e > 0 && (buf[e] & 0xc0) === 0x80) e--;
  return e;
}

function trimAsciiSlice(buf) {
  let s = 0;
  let e = buf.length;
  while (s < e && (buf[s] === 32 || buf[s] === 9 || buf[s] === 13 || buf[s] === 10)) s++;
  while (e > s && (buf[e - 1] === 32 || buf[e - 1] === 9 || buf[e - 1] === 13 || buf[e - 1] === 10)) e--;
  return buf.subarray(s, e);
}

function isWsOnlyStr(s) {
  for (let i = 0; i < s.length; i++) {
    const c = s.charCodeAt(i);
    if (c !== 32 && c !== 9 && c !== 10 && c !== 13) return false;
  }
  return true;
}

function bytesStartsWith(hay, prefix) {
  if (prefix.length > hay.length) return false;
  for (let i = 0; i < prefix.length; i++) {
    if (hay[i] !== prefix[i]) return false;
  }
  return true;
}

function bytesContains(hay, needle) {
  return hay.indexOf(needle) !== -1;
}

function bytesContainsCi(hay, lowerNeedle) {
  const nlen = lowerNeedle.length;
  if (nlen === 0) return true;
  if (nlen > hay.length) return false;
  const limit = hay.length - nlen;
  const first = lowerNeedle[0];
  const nonAlphaFirst = first < 97 || first > 122;
  for (let i = 0; i <= limit; i++) {
    if (nonAlphaFirst) {
      const pos = hay.indexOf(first, i);
      if (pos === -1 || pos > limit) return false;
      i = pos;
    }
    let matched = true;
    for (let j = 0; j < nlen; j++) {
      let c = hay[i + j];
      if (c >= 65 && c <= 90) c += 32;
      if (c !== lowerNeedle[j]) {
        matched = false;
        break;
      }
    }
    if (matched) return true;
  }
  return false;
}

function matchExactAt(buf, pos, needle) {
  if (pos + needle.length > buf.length) return false;
  for (let j = 0; j < needle.length; j++) {
    if (buf[pos + j] !== needle[j]) return false;
  }
  return true;
}

function matchCiAt(buf, pos, lowerNeedle) {
  if (pos + lowerNeedle.length > buf.length) return false;
  for (let j = 0; j < lowerNeedle.length; j++) {
    let c = buf[pos + j];
    if (c >= 65 && c <= 90) c += 32;
    if (c !== lowerNeedle[j]) return false;
  }
  return true;
}

function pathBasenameLower(p) {
  let start = 0;
  for (let i = 0; i < p.length; i++) {
    const c = p.charCodeAt(i);
    if (c === 47 || c === 92) start = i + 1;
  }
  return asciiLowerStr(p.slice(start));
}

function pathExtLower(p) {
  const base = pathBasenameLower(p);
  const dot = base.lastIndexOf(".");
  if (dot <= 0 || dot + 1 >= base.length) return "";
  return base.slice(dot);
}

function splitLineSpans(buf) {
  const spans = [];
  if (buf.length === 0) return spans;
  let pos = 0;
  while (pos < buf.length) {
    const nl = buf.indexOf(10, pos);
    const hasNl = nl !== -1;
    const end = hasNl ? nl + 1 : buf.length;
    const contentEnd = hasNl
      ? nl > pos && buf[nl - 1] === 13
        ? nl - 1
        : nl
      : buf.length > pos && buf[buf.length - 1] === 13
        ? buf.length - 1
        : buf.length;
    spans.push({ start: pos, end, contentEnd });
    pos = end;
  }
  return spans;
}

function stripLineGutter(line) {
  let i = 0;
  while (i < line.length && line[i] === 32) i++;
  const digitStart = i;
  let num = 0;
  while (i < line.length && line[i] >= 48 && line[i] <= 57) {
    if (i - digitStart >= 10) return [null, 0];
    num = num * 10 + (line[i] - 48);
    i++;
  }
  if (i === digitStart || num === 0) return [null, 0];
  // UTF-8 rightwards arrow "→" = 0xE2 0x86 0x92
  if (i + 3 <= line.length && line[i] === 0xe2 && line[i + 1] === 0x86 && line[i + 2] === 0x92) {
    return [num, i + 3];
  }
  if (i < line.length && line[i] === 9) {
    return [num, i + 1];
  }
  if (i < line.length && (line[i] === 124 || line[i] === 58)) {
    if (i + 1 < line.length && line[i + 1] === 32) return [num, i + 2];
    if (i + 1 === line.length) return [num, i + 1];
  }
  return [null, 0];
}

function detectGutter(buf, spans) {
  if (spans.length === 0) {
    return { hasGutter: false, startLine: 1, firstCodeIdx: 0, codeEndIdx: 0, codeLineCount: 0 };
  }
  let firstNum = 0;
  let prevNum = 0;
  let firstCodeIdx = 0;
  let gutterLines = 0;
  let seqOk = 0;
  let nonEmptyBefore = 0;
  let trailingNonEmpty = 0;
  let trailingIsMeta = false;
  let codeEndIdx = 0;
  let inGutterPrefix = true;
  let readWrapper = false;

  for (let i = 0; i < spans.length; i++) {
    const sp = spans[i];
    const line = buf.subarray(sp.start, sp.contentEnd);
    if (line.length === 0) continue;
    if (!inGutterPrefix) {
      trailingNonEmpty++;
      continue;
    }
    const [ln, offset] = stripLineGutter(line);
    if (ln !== null) {
      const delimiter = line[offset - 1] === 32 ? offset - 2 : offset - 1;
      if (!readWrapper && line[delimiter] === 58) {
        return { hasGutter: false, startLine: 1, firstCodeIdx: 0, codeEndIdx: spans.length, codeLineCount: spans.length };
      }
      if (gutterLines === 0) {
        firstNum = ln;
        firstCodeIdx = i;
        seqOk = 1;
      } else if (ln === prevNum + 1) {
        seqOk++;
      }
      prevNum = ln;
      gutterLines++;
      codeEndIdx = i + 1;
    } else if (gutterLines >= 2) {
      inGutterPrefix = false;
      trailingNonEmpty = 1;
      const trLine = trimAsciiSlice(line);
      trailingIsMeta = trLine.length > 0 && (trLine[0] === 60 || trLine[0] === 40);
    } else {
      if (!gutterLines && !readWrapper) {
        const header = trimAsciiSlice(line).subarray(0, 10).toString("utf8");
        readWrapper = ["Read file ", "<file", "<path", "<content>"].some(prefix => header.startsWith(prefix));
      }
      nonEmptyBefore++;
      if (nonEmptyBefore > 2) {
        return {
          hasGutter: false,
          startLine: 1,
          firstCodeIdx: 0,
          codeEndIdx: spans.length,
          codeLineCount: spans.length,
        };
      }
    }
  }

  const trailingOk =
    trailingNonEmpty === 0 ||
    (trailingNonEmpty <= 25 && trailingNonEmpty * 4 <= gutterLines) ||
    (trailingIsMeta && trailingNonEmpty <= 25);

  if (gutterLines >= 2 && seqOk * 10 >= gutterLines * 9 && codeEndIdx > firstCodeIdx && trailingOk) {
    return {
      hasGutter: true,
      startLine: firstNum,
      firstCodeIdx,
      codeEndIdx,
      codeLineCount: codeEndIdx - firstCodeIdx,
    };
  }
  return {
    hasGutter: false,
    startLine: 1,
    firstCodeIdx: 0,
    codeEndIdx: spans.length,
    codeLineCount: spans.length,
  };
}

// ---------------------------------------------------------------------------
// Strict wire JSON parser (matches `std.json.Pull` with surrogates rejected)
// ---------------------------------------------------------------------------

/**
 * One parsed JSON value with its exact source span, so edits touch only that span and numbers,
 * whitespace, escapes and duplicate keys stay observable. `value` holds the decoded string, the
 * array items, or an object's `[key, WireValue]` entries in source order.
 */
class WireValue {
  constructor(kind, src, start, end, value) {
    this.kind = kind;
    this.src = src;
    this.start = start;
    this.end = end;
    this.value = value;
  }
  get isString() {
    return this.kind === "string";
  }
  get isArray() {
    return this.kind === "array";
  }
  get isObject() {
    return this.kind === "object";
  }
  get raw() {
    return this.src.slice(this.start, this.end);
  }
  /** Every value stored under `key`, in source order. */
  all(key) {
    const out = [];
    for (const [k, v] of this.value) if (k === key) out.push(v);
    return out;
  }
  /** The last string value stored under `key`, or "". */
  lastString(key) {
    let out = "";
    for (const [k, v] of this.value) if (k === key && v.isString) out = v.value;
    return out;
  }
  /** Fails when any structural `key` occurs twice: the request is ambiguous and must fail open. */
  requireUnique(...keys) {
    for (const key of keys) if (this.all(key).length > 1) throw new SyntaxError(`duplicate key ${key}`);
  }
}

const WIRE_NUMBER = /-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?/y;
const WIRE_LITERALS = [["true", "bool", true], ["false", "bool", false], ["null", "null", null]];

/**
 * Parses strict RFC 8259 JSON, throwing on malformed input, lone surrogates, and nesting past 128.
 * With `prefix`, only the leading value is consumed and bytes after it are ignored.
 */
function parseWire(src, prefix = false) {
  let at = 0;
  const bad = () => new SyntaxError(`invalid JSON at ${at}`);
  const skipWs = () => {
    for (;;) {
      const c = src.charCodeAt(at);
      if (c !== 32 && c !== 9 && c !== 10 && c !== 13) return;
      at++;
    }
  };
  const readString = () => {
    if (src[at] !== '"') throw bad();
    const start = at;
    let close = start;
    for (;;) {
      close = src.indexOf('"', close + 1);
      if (close === -1) throw bad();
      let slashes = 0;
      while (src.charCodeAt(close - 1 - slashes) === 92) slashes++;
      if ((slashes & 1) === 0) break;
    }
    const inner = src.slice(start + 1, close);
    let text = inner;
    if (inner.includes("\\")) text = JSON.parse(src.slice(start, close + 1));
    else if (/[\x00-\x1f]/.test(inner)) throw bad();
    if (!text.isWellFormed()) throw bad();
    at = close + 1;
    return text;
  };
  const readValue = (depth) => {
    skipWs();
    const start = at;
    const c = src[at];
    if (c === '"') {
      const text = readString();
      return new WireValue("string", src, start, at, text);
    }
    if (c === "{" || c === "[") {
      if (depth >= MAX_WIRE_JSON_DEPTH) throw bad();
      const isObject = c === "{";
      const close = isObject ? "}" : "]";
      const items = [];
      at++;
      skipWs();
      if (src[at] === close) {
        at++;
      } else {
        for (;;) {
          if (isObject) {
            skipWs();
            const key = readString();
            skipWs();
            if (src[at] !== ":") throw bad();
            at++;
            items.push([key, readValue(depth + 1)]);
          } else {
            items.push(readValue(depth + 1));
          }
          skipWs();
          const sep = src[at];
          if (sep !== "," && sep !== close) throw bad();
          at++;
          if (sep === close) break;
        }
      }
      return new WireValue(isObject ? "object" : "array", src, start, at, items);
    }
    for (const [word, kind, value] of WIRE_LITERALS) {
      if (src.startsWith(word, at)) {
        at += word.length;
        return new WireValue(kind, src, start, at, value);
      }
    }
    WIRE_NUMBER.lastIndex = at;
    if (!WIRE_NUMBER.test(src)) throw bad();
    at = WIRE_NUMBER.lastIndex;
    return new WireValue("number", src, start, at, null);
  };
  const root = readValue(0);
  if (!prefix) {
    skipWs();
    if (at !== src.length) throw bad();
  }
  return root;
}

/** Accepts a parsed `WireValue` or any plain JSON-compatible value. */
function asWire(val) {
  return val instanceof WireValue ? val : parseWire(JSON.stringify(val));
}

/** Replaces each `{ start, end, text }` span of `src`, leaving every other character untouched. */
function spliceEdits(src, edits) {
  edits.sort((a, b) => a.start - b.start);
  let out = "";
  let pos = 0;
  for (const ed of edits) {
    if (ed.start < pos) throw new Error("overlapping edits");
    out += src.slice(pos, ed.start) + ed.text;
    pos = ed.end;
  }
  return out + src.slice(pos);
}

export function isFileReadToolName(toolName) {
  const lower = asciiLowerStr(toolName || "");
  return (
    lower === "read" ||
    lower === "read_file" ||
    lower === "view_file" ||
    lower === "readfile" ||
    lower === "viewfile" ||
    lower === "file_read" ||
    lower === "open_file" ||
    lower === "cat" ||
    lower === "str_replace_based_edit_tool" ||
    lower === "str_replace_editor" ||
    lower === "text_editor" ||
    lower === "view"
  );
}

function isFileReadToolForSnapshot(toolName) {
  const lower = asciiLowerStr(toolName || "");
  return (
    lower === "read" ||
    lower === "read_file" ||
    lower === "view_file" ||
    lower === "readfile" ||
    lower === "viewfile" ||
    lower === "file_read" ||
    lower === "open_file" ||
    lower === "cat"
  );
}

// ---------------------------------------------------------------------------
// Sensitive-path & credential screening
// ---------------------------------------------------------------------------

function percentDecodeAscii(s) {
  if (!s.includes("%")) return s;
  try {
    return decodeURIComponent(s);
  } catch {
    return s;
  }
}

function stripTrailingLineRange(s) {
  const lastColon = s.lastIndexOf(":");
  if (lastColon === -1 || lastColon + 1 >= s.length) return s;
  let hasDigit = false;
  for (let j = lastColon + 1; j < s.length; j++) {
    const c = s.charCodeAt(j);
    if (c >= 48 && c <= 57) hasDigit = true;
    else if (c !== 45 && c !== 44) return s;
  }
  return hasDigit ? s.slice(0, lastColon) : s;
}

function normalizePathForGuard(p) {
  let norm = asciiLowerStr(percentDecodeAscii(p));
  if (norm.startsWith("file://")) norm = norm.slice(7);
  let cut = norm.length;
  const q = norm.indexOf("?");
  const hash = norm.indexOf("#");
  if (q !== -1 && q < cut) cut = q;
  if (hash !== -1 && hash < cut) cut = hash;
  norm = norm.slice(0, cut).trim();
  norm = stripTrailingLineRange(norm).replaceAll("\\", "/");
  while (norm.length > 1 && norm.endsWith("/")) norm = norm.slice(0, -1);
  return norm;
}

export function isSensitiveFilePath(p) {
  if (!p) return false;
  const norm = normalizePathForGuard(p);
  if (!norm) return false;
  if (
    norm.startsWith(".ssh/") ||
    norm.includes("/.ssh/") ||
    norm.startsWith(".aws/") ||
    norm.includes("/.aws/") ||
    norm.startsWith(".kube/") ||
    norm.includes("/.kube/") ||
    norm.startsWith(".docker/") ||
    norm.includes("/.docker/") ||
    norm.startsWith(".gnupg/") ||
    norm.includes("/.gnupg/") ||
    norm.startsWith("/proc/") ||
    norm.startsWith("proc/")
  ) {
    return true;
  }
  const baseStart = norm.lastIndexOf("/") + 1;
  const base = norm.slice(baseStart);
  if (
    base === ".env" ||
    base.startsWith(".env") ||
    base.endsWith(".env") ||
    base === ".dev.vars" ||
    base === ".npmrc" ||
    base === ".netrc" ||
    base === "_netrc" ||
    base === ".pgpass" ||
    base === ".pypirc" ||
    base === ".htpasswd" ||
    base === ".vault-token" ||
    base === ".bash_history" ||
    base === ".zsh_history" ||
    base === "auth.json" ||
    base === "hosts.yml" ||
    base === "wrangler.toml" ||
    base === "terraform.tfstate"
  ) {
    return true;
  }
  if (
    base.endsWith(".pem") ||
    base.endsWith(".key") ||
    base.endsWith(".key.bak") ||
    base.endsWith(".p8") ||
    base.endsWith(".p12") ||
    base.endsWith(".pfx") ||
    base.endsWith(".jks") ||
    base.endsWith(".keystore") ||
    base.endsWith(".kdbx") ||
    base.endsWith(".ppk") ||
    base.endsWith(".tfvars") ||
    base.endsWith(".tfstate")
  ) {
    return true;
  }
  if (
    base.startsWith("id_rsa") ||
    base.startsWith("id_ed25519") ||
    base.startsWith("id_ecdsa") ||
    base.startsWith("id_dsa")
  ) {
    return true;
  }
  if (
    norm.includes("secret") ||
    norm.includes("credential") ||
    norm.includes("password") ||
    norm.includes("passwd") ||
    norm.includes("token") ||
    norm.includes("private_key") ||
    norm.includes("private-key") ||
    norm.includes("service-account") ||
    norm.includes("service_account")
  ) {
    return true;
  }
  return false;
}

const SECRET_PREFIXES = [
  Buffer.from("sk-ant-"),
  Buffer.from("sk-proj-"),
  Buffer.from("sk-live-"),
  Buffer.from("sk-test-"),
  Buffer.from("sk-oai-"),
  Buffer.from("sk-secret-"),
  Buffer.from("ghp_"),
  Buffer.from("gho_"),
  Buffer.from("ghs_"),
  Buffer.from("ghu_"),
  Buffer.from("github_pat_"),
  Buffer.from("glpat-"),
];
const SECRET_KVS = [
  Buffer.from("api_key="),
  Buffer.from("api-key="),
  Buffer.from("apikey="),
  Buffer.from("secret="),
  Buffer.from("password="),
  Buffer.from("passwd="),
  Buffer.from("access_token="),
  Buffer.from("refresh_token="),
  Buffer.from("client_secret="),
  Buffer.from("aws_secret_access_key="),
];
const B_BEGIN = Buffer.from("-----BEGIN ");
const B_DASHES = Buffer.from("-----");
const B_PRIV_KEY = Buffer.from("PRIVATE KEY");
const B_BEARER = Buffer.from("bearer ");
const B_BASIC = Buffer.from("basic ");
const B_X_API_KEY = Buffer.from("x-api-key");
const B_AUTH = Buffer.from("authorization");
const B_SK = Buffer.from("sk-");
const B_XOXB = Buffer.from("xoxb-");
const B_XOXP = Buffer.from("xoxp-");
const B_AKIA = Buffer.from("AKIA");
const B_ASIA = Buffer.from("ASIA");

function isCredTokenByte(c) {
  return (
    (c >= 65 && c <= 90) ||
    (c >= 97 && c <= 122) ||
    (c >= 48 && c <= 57) ||
    c === 45 ||
    c === 95 ||
    c === 46 ||
    c === 43 ||
    c === 47 ||
    c === 61
  );
}

function isCredWordByte(c) {
  return (c >= 97 && c <= 122) || (c >= 65 && c <= 90) || (c >= 48 && c <= 57) || c === 95;
}

function isWordBoundaryBefore(buf, pos) {
  return pos === 0 || !isCredWordByte(buf[pos - 1]);
}

function isNonPlaceholderSecret(buf) {
  if (buf.length < 6) return false;
  const s = buf.toString("ascii");
  return s !== "<redacted>" && s !== "redacted" && s !== "REDACTED" && s !== "...";
}

function credTokenSpanEnd(buf, start) {
  let i = start;
  while (i < buf.length && isCredTokenByte(buf[i])) i++;
  return i;
}

function credKvValueEnd(buf, start) {
  let i = start;
  while (i < buf.length) {
    const c = buf[i];
    if (
      c === 32 || c === 9 || c === 10 || c === 13 ||
      c === 34 || c === 39 || c === 44 || c === 38 ||
      c === 59 || c === 125 || c === 93
    ) {
      break;
    }
    i++;
  }
  return i;
}

function matchSecretPrefixAt(buf, pos) {
  if (!isWordBoundaryBefore(buf, pos)) return -1;
  for (const pfx of SECRET_PREFIXES) {
    if (matchExactAt(buf, pos, pfx)) {
      const end = credTokenSpanEnd(buf, pos + pfx.length);
      if (end - (pos + pfx.length) >= 6) return end;
    }
  }
  if (matchExactAt(buf, pos, B_SK)) {
    const end = credTokenSpanEnd(buf, pos + 3);
    // Real keys mix in digits. CSS names such as `sk-toggleable__label-content` do not.
    if (end - (pos + 3) >= 20 && /[0-9]/.test(buf.toString("latin1", pos, end))) return end;
  }
  if (matchExactAt(buf, pos, B_XOXB) || matchExactAt(buf, pos, B_XOXP)) {
    const end = credTokenSpanEnd(buf, pos + 5);
    if (end - (pos + 5) >= 8) return end;
  }
  if (matchExactAt(buf, pos, B_AKIA) || matchExactAt(buf, pos, B_ASIA)) {
    const end = credTokenSpanEnd(buf, pos + 4);
    if (end - (pos + 4) >= 16) return end;
  }
  return -1;
}

const BEARER_PROSE = new Set(["", "token", "tokens", "auth", "authentication", "authorization", "scheme"]);

/** Base64 of printable `user:password` text, the only form a Basic credential takes. */
function isBasicCredential(token) {
  const body = token.replace(/[=.]+$/, "");
  if (!/^[A-Za-z0-9+/_-]*$/.test(body)) return false;
  const bytes = Buffer.from(body, "base64").subarray(0, Math.floor((body.length * 6) / 8));
  return bytes.includes(58) && bytes.every((b) => b >= 32 && b !== 127);
}

/** `password=None`, `password=password`, `password=self.password` and `password=f(password)` hide nothing. */
function isCodeReference(key, value) {
  if (["None", "None)", "None):", "undefined"].includes(value)) return true;
  const m = value.match(/^(?![0-9.])[A-Za-z0-9_.]+/);
  if (!m) return false;
  const rest = value[m[0].length];
  if (rest !== undefined && !")([".includes(rest)) return false;
  if (rest !== undefined && rest !== ")" && !m[0].includes(".")) return value.includes(key);
  return /^(?:self|this)\./i.test(value) || m[0].split(".").at(-1).toLowerCase() === key.toLowerCase();
}

function matchSecretHeaderOrKvAt(buf, pos) {
  if (!isWordBoundaryBefore(buf, pos)) return false;
  if (matchCiAt(buf, pos, B_BEARER) || matchCiAt(buf, pos, B_BASIC)) {
    let vstart = pos + (matchCiAt(buf, pos, B_BEARER) ? 7 : 6);
    while (vstart < buf.length && (buf[vstart] === 32 || buf[vstart] === 9)) vstart++;
    const vend = credTokenSpanEnd(buf, vstart);
    const token = buf.subarray(vstart, vend);
    const text = token.toString("latin1");
    const real = matchCiAt(buf, pos, B_BEARER) ? !BEARER_PROSE.has(text.replace(/\.+$/, "")) : /[0-9]/.test(text) || isBasicCredential(text);
    if (isNonPlaceholderSecret(token) && real) return true;
  }
  for (const hk of [B_X_API_KEY, B_AUTH]) {
    if (matchCiAt(buf, pos, hk)) {
      let p = pos + hk.length;
      while (p < buf.length && buf[p] === 92) p++;
      if (p < buf.length && (buf[p] === 34 || buf[p] === 39)) p++;
      while (p < buf.length && (buf[p] === 32 || buf[p] === 9)) p++;
      if (p < buf.length && buf[p] === 58 && buf[p + 1] !== 58) {
        let vstart = p + 1;
        while (vstart < buf.length && (buf[vstart] === 32 || buf[vstart] === 9)) vstart++;
        while (vstart < buf.length && buf[vstart] === 92) vstart++;
        if (vstart < buf.length && (buf[vstart] === 34 || buf[vstart] === 39)) vstart++;
        let vend = credKvValueEnd(buf, vstart);
        while (vend > vstart && buf[vend - 1] === 92) vend--;
        if (matchCiAt(buf, vstart, B_BEARER) || matchCiAt(buf, vstart, B_BASIC)) {
          let s2 = vstart + (matchCiAt(buf, vstart, B_BEARER) ? 7 : 6);
          while (s2 < buf.length && (buf[s2] === 32 || buf[s2] === 9)) s2++;
          vend = credTokenSpanEnd(buf, s2);
          vstart = s2;
        }
        if (isNonPlaceholderSecret(buf.subarray(vstart, vend))) return true;
      }
    }
  }
  for (const kv of SECRET_KVS) {
    if (matchCiAt(buf, pos, kv)) {
      let vstart = pos + kv.length;
      if (vstart < buf.length && (buf[vstart] === 34 || buf[vstart] === 39)) vstart++;
      const vend = credKvValueEnd(buf, vstart);
      const value = buf.subarray(vstart, vend);
      const quoted = vstart > pos + kv.length;
      if (isNonPlaceholderSecret(value) && (quoted || !isCodeReference(kv.toString("latin1", 0, kv.length - 1), value.toString("latin1")))) return true;
    }
  }
  return false;
}

export function containsCredentialPattern(input) {
  const buf = Buffer.isBuffer(input) ? input : Buffer.from(input, "utf8");
  const n = buf.length;
  if (n < 10) return false;
  let prevWord = false;
  for (let i = 0; i < n; i++) {
    const c = buf[i];
    const isW = isCredWordByte(c);
    if (prevWord) {
      if (isW) continue;
      prevWord = false;
    }
    if (c === 45 && i + 11 <= n && buf[i + 1] === 45 && buf[i + 2] === 45 && matchExactAt(buf, i, B_BEGIN)) {
      const hdrLim = Math.min(i + 96, n);
      const hdrEnd = buf.subarray(0, hdrLim).indexOf(B_DASHES, i + 11);
      if (hdrEnd !== -1 && buf.subarray(i, hdrEnd).includes(B_PRIV_KEY)) {
        return true;
      }
    } else if (isW && i + 6 <= n) {
      const c2 = buf[i + 1];
      const c3 = buf[i + 2];
      if (
        (c === 115 && c2 === 107 && c3 === 45) ||
        (c === 103 && (c2 === 104 || c2 === 105 || c2 === 108)) ||
        (c === 120 && c2 === 111 && c3 === 120) ||
        (c === 65 && (c2 === 75 || c2 === 83) && c3 === 73)
      ) {
        if (matchSecretPrefixAt(buf, i) !== -1) return true;
      }
      const lo1 = c | 32;
      const lo2 = c2 | 32;
      if (
        (lo1 === 98 && (lo2 === 101 || lo2 === 97)) ||
        (lo1 === 120 && c2 === 45) ||
        (lo1 === 97 && (lo2 === 117 || lo2 === 112 || lo2 === 99 || lo2 === 119)) ||
        (lo1 === 115 && lo2 === 101) ||
        (lo1 === 112 && lo2 === 97) ||
        (lo1 === 114 && lo2 === 101) ||
        (lo1 === 99 && lo2 === 108)
      ) {
        if (matchSecretHeaderOrKvAt(buf, i)) return true;
      }
    }
    prevWord = isW;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Explicit-range escape hatch detection
// ---------------------------------------------------------------------------

const RANGE_KEYS = new Set([
  "offset",
  "limit",
  "start_line",
  "end_line",
  "startLine",
  "endLine",
  "StartLine",
  "EndLine",
  "view_range",
  "ViewRange",
  "line_range",
  "LineRange",
  "lines",
]);

const PATH_KEYS = new Set([
  "file_path",
  "path",
  "filePath",
  "filepath",
  "target_file",
  "absolute_path",
  "filename",
  "file",
]);

function hasHeadOrTailNumFlag(lower) {
  return /(?:^|[^a-z0-9_])(?:head|tail) -[0-9]/.test(lower);
}

function hasAwkNrFilter(lower) {
  if (!lower.includes("awk ")) return false;
  return /(?:^|[^a-z0-9_])f?nr[ \t]*(?:>|<|==)/.test(lower);
}

const FILE_DUMPS = new Set(["cat", "nl", "bat", "head", "tail", "less", "more", "type", "get-content"]);

export function isShellRangeCommand(cmd) {
  const lower = asciiLowerStr(cmd || "");
  if (/sed -(?:n|en|rn|-quiet|-silent)/.test(lower) || hasAwkNrFilter(lower)) return true;
  let chain = 0;
  let firstPipe = null;
  let start = 0;
  let quote = "";
  for (let i = 0; i <= lower.length; i++) {
    const c = lower[i];
    if (c !== undefined) {
      if (quote) {
        if (c === quote) quote = "";
        else if (quote === '"' && c === "\\" && i + 1 < lower.length) i++;
        continue;
      }
      if (c === "'" || c === '"') {
        quote = c;
        continue;
      }
    }
    const pair = (c === "&" || c === "|") && lower[i + 1] === c;
    if (c !== undefined && !pair && c !== ";" && c !== "\n" && c !== "|") continue;
    const seg = lower.slice(start, i);
    if (seg.includes("head -n") || seg.includes("tail -n") || hasHeadOrTailNumFlag(seg)) {
      if (start === chain) return true;
      const first = lower.slice(chain, firstPipe).trimStart();
      if (FILE_DUMPS.has(first.split(/[ \t]+/).find(t => !t.includes("=")))) return true;
    }
    if (pair) i++;
    start = i + 1;
    if (pair || c !== "|") {
      chain = start;
      firstPipe = null;
    } else if (firstPipe === null) firstPipe = i;
  }
  return false;
}

// ---------------------------------------------------------------------------
// Pass 1 — Build, Test & CLI Log Compactor
// ---------------------------------------------------------------------------

const LogKind = {
  GenericCli: 0,
  Pytest: 1,
  JestVitest: 2,
  CargoOrBlood: 3,
  GoTest: 4,
  JsBuildLint: 5,
  Git: 6,
  PyUnittest: 7,
  NodeTest: 8,
};

function stripAnsiAndCr(input, preserveCrlf) {
  const firstEsc = input.indexOf(27);
  const firstCr = input.indexOf(13);
  if (firstEsc === -1 && firstCr === -1) {
    return { buf: input, modified: false, hadAnsiOrCr: false };
  }
  const out = [];
  let hadAnsiOrCr = false;
  let lineStart = 0;
  let i = 0;
  while (i < input.length) {
    const c = input[i];
    if (c === 27) {
      hadAnsiOrCr = true;
      if (i + 1 >= input.length) break;
      const nxt = input[i + 1];
      if (nxt === 91) {
        i += 2;
        while (i < input.length) {
          const fb = input[i++];
          if (fb >= 64 && fb <= 126) break;
        }
      } else if (nxt === 93) {
        i += 2;
        while (i < input.length) {
          const ob = input[i];
          if (ob === 7) {
            i++;
            break;
          }
          if (ob === 27 && i + 1 < input.length && input[i + 1] === 92) {
            i += 2;
            break;
          }
          i++;
        }
      } else if (nxt >= 40 && nxt <= 43) {
        i += i + 2 < input.length ? 3 : input.length - i;
      } else {
        i += 2;
      }
      continue;
    }
    if (c === 13) {
      let j = i;
      while (j < input.length && input[j] === 13) j++;
      if (j < input.length && input[j] === 10) {
        if (preserveCrlf) {
          for (let k = i; k <= j; k++) out.push(input[k]);
        } else {
          out.push(10);
        }
        lineStart = out.length;
        i = j + 1;
        continue;
      }
      if (out.length > lineStart) out.length = lineStart;
      hadAnsiOrCr = true;
      i = j;
      continue;
    }
    out.push(c);
    if (c === 10) lineStart = out.length;
    i++;
  }
  return { buf: Buffer.from(out), modified: true, hadAnsiOrCr };
}

const B_PCT_BR = Buffer.from("%]");
const B_AT_SP = Buffer.from("at ");
const B_FILE_Q = Buffer.from('File "');
const B_0X = Buffer.from("0x");
const B_WARN_CI = Buffer.from("warning:");
const B_NPM_WARN_CI = Buffer.from("npm warn");
const B_WARN_UP = Buffer.from("WARN");
const B_DEP_WARN = Buffer.from("DeprecationWarning");
const B_ERR_TS = Buffer.from("error TS");
const B_CHECK_MARK = Buffer.from("✓ ");
const B_SQRT_MARK = Buffer.from("√ ");
const B_CIRCLE_MARK = Buffer.from("○ ");
const B_CROSS_MARK = Buffer.from("✖ ");

function isPytestDotProgressLine(trimmed) {
  if (trimmed.length < 6) return false;
  const pp = trimmed.indexOf(B_PCT_BR);
  if (pp === -1 || pp + 2 !== trimmed.length) return false;
  const br = trimmed.indexOf(91);
  if (br === -1 || br >= pp || br === 0) return false;
  let dotCount = 0;
  for (let i = 0; i < br; i++) {
    const c = trimmed[i];
    if (c === 46 || c === 115 || c === 120) dotCount++;
    else if (c !== 32) return false;
  }
  return dotCount >= 1;
}

function isThirdPartyStackFrame(raw, tr) {
  const looksLikeFrame =
    bytesStartsWith(tr, B_AT_SP) ||
    bytesStartsWith(tr, B_FILE_Q) ||
    bytesStartsWith(tr, B_0X) ||
    (raw.length > 0 && raw[0] === 9) ||
    (tr.length >= 2 && tr[0] === 35 && tr[1] >= 48 && tr[1] <= 57);
  if (!looksLikeFrame) return false;
  const s = tr.toString("utf8");
  return (
    s.includes("node_modules/") ||
    s.includes("/site-packages/") ||
    s.includes("/dist-packages/") ||
    s.includes("/.cargo/registry/") ||
    s.includes("/usr/lib/") ||
    s.includes("/lib/python") ||
    s.includes("node:internal/") ||
    s.includes("internal/modules/") ||
    s.includes("<frozen importlib") ||
    s.includes("runtime/panic.go") ||
    s.includes("testing/testing.go")
  );
}

function isWarningOrDiagLine(tr) {
  return (
    bytesContainsCi(tr, B_WARN_CI) ||
    bytesContainsCi(tr, B_NPM_WARN_CI) ||
    bytesContains(tr, B_WARN_UP) ||
    bytesContains(tr, B_DEP_WARN) ||
    bytesContains(tr, B_ERR_TS)
  );
}

function isGitProgressLine(tr) {
  const s = tr.toString("ascii");
  return (
    s.startsWith("remote: Counting objects") ||
    s.startsWith("remote: Compressing objects") ||
    s.startsWith("remote: Total ") ||
    s.startsWith("remote: Enumerating objects") ||
    s.startsWith("Receiving objects:") ||
    s.startsWith("Resolving deltas:") ||
    s.startsWith("Unpacking objects:") ||
    s.startsWith("Counting objects:") ||
    s.startsWith("Compressing objects:") ||
    s.startsWith("Writing objects:")
  );
}

/** Lines only Node's `spec` reporter prints; its `✔ ` lines alone are shared with other runners. */
function isNodeSpecMarker(ts) {
  return ts.startsWith("ℹ tests ") || ts.startsWith("ℹ pass ") || ts.startsWith("ℹ fail ") || isNodeFailHeading(ts);
}

function isNodeFailHeading(ts) {
  return ts.startsWith("✖ failing tests:");
}

/** Node spec lines that must survive untouched: failing tests and run totals. */
function isNodeVerbatimLine(ts) {
  return ts.startsWith("✖ ") || ts.startsWith("ℹ ");
}

function isUnittestPass(t) {
  return t.includes(" (") &&
    (t.endsWith(") ... ok") || t.includes(") ... skipped") || t.endsWith(") ... expected failure"));
}

function isUnittestSummary(t) {
  return t.startsWith("Ran ") && t.includes(" test") && t.includes(" in ");
}

function detectLogKind(buf, spans) {
  let unittestHits = 0;
  let nodeMarkers = 0;
  let nodeChecks = 0;
  let pytestHits = 0;
  let jestHits = 0;
  let cargoHits = 0;
  let goHits = 0;
  let jsHits = 0;
  let gitHits = 0;
  let hasTpFrames = false;
  let hasDupWarn = false;
  let hasConsecDup = false;
  const warnSet = new Set();
  let prevHash = 0n;
  let prevLen = -1;
  let runLen = 0;
  let tpRun = 0;

  for (let i = 0; i < spans.length; i++) {
    const sp = spans[i];
    const raw = buf.subarray(sp.start, sp.contentEnd);
    const tr = trimAsciiSlice(raw);
    if (tr.length === 0) continue;
    const anyRunner = unittestHits >= 2 || jestHits >= 2 || cargoHits >= 2 || goHits >= 2 || jsHits >= 2 || gitHits >= 2;
    if (!anyRunner) {
      const lh = fnv1a64(raw);
      if (lh === prevHash && raw.length === prevLen) {
        runLen++;
        if (runLen >= 3) hasConsecDup = true;
      } else {
        prevHash = lh;
        prevLen = raw.length;
        runLen = 1;
      }
      if (isThirdPartyStackFrame(raw, tr)) {
        tpRun++;
        if (tpRun >= 2) hasTpFrames = true;
      } else {
        tpRun = 0;
      }
      if (isWarningOrDiagLine(tr)) {
        const wh = fnv1a64(tr);
        if (warnSet.has(wh)) hasDupWarn = true;
        else warnSet.add(wh);
      }
    }
    const ts = tr.toString("utf8");
    if (
      ts.includes("=== FAILURES ===") ||
      ts.includes("=== ERRORS ===") ||
      ts.includes("=== short test summary info ===") ||
      ts.includes("test session starts") ||
      ts.includes(" PASSED") ||
      ts.includes(" SKIPPED") ||
      isPytestDotProgressLine(tr)
    ) {
      pytestHits++;
      if (pytestHits >= 2) return [LogKind.Pytest, false, false, false];
    }
    if (isUnittestPass(ts) || isUnittestSummary(ts) ||
        (ts.includes(" (") && (ts.endsWith(") ... FAIL") || ts.endsWith(") ... ERROR") ||
          ts.endsWith(") ... unexpected success")))) {
      unittestHits++;
    }
    if (isNodeSpecMarker(ts)) nodeMarkers++;
    else if (ts.startsWith("✔ ")) nodeChecks++;
    if (
      ts.startsWith("PASS ") ||
      ts.startsWith("FAIL ") ||
      ts.startsWith("Test Suites:") ||
      ts.startsWith("Test Files ") ||
      ts.startsWith("✔ ") || bytesStartsWith(tr, B_CHECK_MARK) ||
      bytesStartsWith(tr, B_SQRT_MARK)
    ) {
      jestHits++;
    }
    if (
      ts.startsWith("Compiling ") ||
      ts.startsWith("Downloading ") ||
      ts.startsWith("Downloaded ") ||
      ts.startsWith("Checking ") ||
      ts.startsWith("Fresh ") ||
      ts.startsWith("Locking ") ||
      ts.startsWith("Updating ") ||
      ts.startsWith("test result:") ||
      ts.startsWith("ok listed=") ||
      (ts.startsWith("test ") && (ts.includes(" ... ok") || ts.includes(" ... FAILED") || ts.includes(" ... ignored")))
    ) {
      cargoHits++;
    }
    if (
      ts.startsWith("=== RUN") ||
      ts.startsWith("=== PAUSE") ||
      ts.startsWith("=== CONT") ||
      ts.startsWith("--- PASS:") ||
      ts.startsWith("--- FAIL:") ||
      ts.startsWith("ok  \t") ||
      ts.startsWith("FAIL\t")
    ) {
      goHits++;
    }
    if (
      ts.startsWith("npm notice") ||
      ts.startsWith("npm warn") ||
      ts.startsWith("npm http fetch") ||
      ts.startsWith("error TS") ||
      ts.startsWith("ERROR in") ||
      (ts.startsWith("added ") && ts.includes("packages")) ||
      (ts.startsWith("asset ") && ts.includes("[emitted]")) ||
      ts.includes("modules transformed") ||
      (ts.startsWith("dist/") && ts.includes("kB")) ||
      bytesStartsWith(tr, B_CROSS_MARK)
    ) {
      jsHits++;
    }
    if (isGitProgressLine(tr) || ts.startsWith("diff --git ") || ts.startsWith("CONFLICT ")) {
      gitHits++;
    }
  }

  let kind = LogKind.GenericCli;
  if (pytestHits >= 2) kind = LogKind.Pytest;
  else if (unittestHits >= 2) kind = LogKind.PyUnittest;
  else if (nodeMarkers >= 1 && nodeMarkers + nodeChecks >= 2) kind = LogKind.NodeTest;
  else if (jestHits >= 2) kind = LogKind.JestVitest;
  else if (cargoHits >= 2) kind = LogKind.CargoOrBlood;
  else if (goHits >= 2) kind = LogKind.GoTest;
  else if (jsHits >= 2) kind = LogKind.JsBuildLint;
  else if (gitHits >= 2) kind = LogKind.Git;
  return [kind, hasTpFrames, hasDupWarn, hasConsecDup];
}

function shouldCollapsePassingOrProgress(kind, tr, inPytestFail, inGitDiff) {
  if (tr.length === 0) return false;
  const ts = tr.toString("utf8");
  switch (kind) {
    case LogKind.Pytest:
      if (inPytestFail || ts.includes("FAILED") || ts.includes("ERROR")) return false;
      return ts.includes(" PASSED") || ts.includes(" SKIPPED") || ts.includes(" XFAIL") || isPytestDotProgressLine(tr);
    case LogKind.PyUnittest:
      return !inPytestFail && isUnittestPass(ts);
    case LogKind.NodeTest:
      // `✖ ` / `ℹ ` lines and the failure-details section are handled before this runs.
      return ts.startsWith("✔ ");
    case LogKind.JestVitest:
      if (
        ts.startsWith("FAIL ") ||
        ts.startsWith("Test Suites:") ||
        ts.startsWith("Tests:") ||
        ts.startsWith("Test Files")
      ) {
        return false;
      }
      return (
        ts.startsWith("PASS ") ||
        ts.startsWith("✔ ") || bytesStartsWith(tr, B_CHECK_MARK) ||
        bytesStartsWith(tr, B_SQRT_MARK) ||
        bytesStartsWith(tr, B_CIRCLE_MARK)
      );
    case LogKind.CargoOrBlood:
      if (
        ts.startsWith("test result:") ||
        ts.startsWith("Finished ") ||
        ts.startsWith("ok listed=") ||
        ts.includes("FAILED")
      ) {
        return false;
      }
      return (
        ts.startsWith("Compiling ") ||
        ts.startsWith("Downloading ") ||
        ts.startsWith("Downloaded ") ||
        ts.startsWith("Checking ") ||
        ts.startsWith("Fresh ") ||
        ts.startsWith("Locking ") ||
        ts.startsWith("Updating ") ||
        (ts.startsWith("test ") && (ts.includes(" ... ok") || ts.includes(" ... ignored")))
      );
    case LogKind.GoTest:
      if (ts.startsWith("--- FAIL:") || ts.startsWith("FAIL\t")) return false;
      return (
        ts.startsWith("=== RUN") ||
        ts.startsWith("=== PAUSE") ||
        ts.startsWith("=== CONT") ||
        ts.startsWith("--- PASS:") ||
        ts.startsWith("ok  \t") ||
        ts.startsWith("ok \t")
      );
    case LogKind.JsBuildLint:
      if (ts.startsWith("error TS") || ts.startsWith("ERROR in") || bytesStartsWith(tr, B_CROSS_MARK)) return false;
      return (
        ts.startsWith("npm notice") ||
        ts.startsWith("npm http fetch") ||
        (ts.startsWith("added ") && ts.includes("packages")) ||
        (ts.startsWith("asset ") && ts.includes("[emitted]")) ||
        (ts.startsWith("dist/") && ts.includes("kB") && ts.includes("gzip:")) ||
        (bytesStartsWith(tr, B_CHECK_MARK) && ts.includes("modules transformed")) ||
        ts.startsWith("transforming (") ||
        ts.startsWith("rendering chunks")
      );
    case LogKind.Git:
      if (inGitDiff || ts.startsWith("CONFLICT") || ts.startsWith("UU ")) return false;
      return isGitProgressLine(tr);
    default:
      return false;
  }
}

function isDiffBodyOrHeaderLine(raw) {
  if (raw.length === 0) return false;
  const c = raw[0];
  if (c === 32 || c === 43 || c === 45 || c === 92) return true;
  const s = raw.toString("ascii");
  return (
    s.startsWith("index ") ||
    s.startsWith("@@ ") ||
    s.startsWith("@@@ ") ||
    s.startsWith("diff --git ") ||
    s.startsWith("diff --cc ") ||
    s.startsWith("new file") ||
    s.startsWith("deleted file") ||
    s.startsWith("rename ") ||
    s.startsWith("copy from ") ||
    s.startsWith("copy to ") ||
    s.startsWith("dissimilarity ") ||
    s.startsWith("old mode") ||
    s.startsWith("new mode") ||
    s.startsWith("similarity ") ||
    s.startsWith("Binary files")
  );
}

function capQuoteText(text, maxBytes) {
  const b = Buffer.from(text, "utf8");
  const limit = utf8FloorBoundary(b, maxBytes);
  const out = Buffer.allocUnsafe(limit);
  for (let i = 0; i < limit; i++) {
    const c = b[i];
    if (c === 34) out[i] = 39;
    else if (c === 10 || c === 13 || c === 9) out[i] = 32;
    else out[i] = c;
  }
  const s = out.toString("utf8");
  return b.length > limit ? `${s}...` : s;
}

export function compactLogsOpt(inp) {
  const origBuf = Buffer.isBuffer(inp.content) ? inp.content : Buffer.from(inp.content, "utf8");
  if (inp.hasExplicitRange || origBuf.length < 96) return null;
  if (inp.metaKnown) {
    const lowTool = asciiLowerStr(inp.toolName || "");
    if (
      isFileReadToolName(lowTool) ||
      lowTool === "grep" ||
      lowTool === "rg" ||
      lowTool === "ripgrep" ||
      lowTool === "grep_search" ||
      lowTool === "search_files" ||
      lowTool === "glob" ||
      lowTool === "find_files" ||
      lowTool === "list_dir"
    ) {
      return null;
    }
  }
  const hasDiffMarkers =
    origBuf.includes("diff --git ") ||
    origBuf.includes("diff --cc ") ||
    origBuf.includes("@@ -") ||
    origBuf.includes("@@@ ");
  const cleaned = stripAnsiAndCr(origBuf, hasDiffMarkers);
  const work = cleaned.modified ? cleaned.buf : origBuf;
  const spans = splitLineSpans(work);
  if (spans.length === 0) return null;
  if (detectGutter(work, spans).hasGutter) return null;

  const [kind, hasTpFrames, hasDupWarn, hasConsecDup] = detectLogKind(work, spans);
  if (
    kind === LogKind.GenericCli &&
    !cleaned.hadAnsiOrCr &&
    !hasTpFrames &&
    !hasDupWarn &&
    !hasConsecDup
  ) {
    return null;
  }

  const parts = [];
  let omittedPass = 0;
  let tpBuf = [];
  let lastSpan = null;
  let lastCount = 0;
  const warnSeenIdx = new Map();
  const warnTexts = [];
  const warnCounts = [];
  let inPytestFail = false;
  let inNodeFail = false;
  let inDiffHunk = false;
  let diffBlankKeepUntil = 0;

  const flushOmittedPass = () => {
    if (omittedPass > 0) {
      parts.push(Buffer.from(`[transfusion: ${omittedPass} passing/progress lines omitted]\n`, "utf8"));
      omittedPass = 0;
    }
  };
  const flushTpFrames = () => {
    if (tpBuf.length === 0) return;
    if (tpBuf.length === 1) {
      const sp = tpBuf[0];
      parts.push(work.subarray(sp.start, sp.contentEnd));
      parts.push(Buffer.from("\n"));
    } else {
      parts.push(Buffer.from(`[transfusion: ${tpBuf.length} third-party/stdlib stack frames omitted]\n`, "utf8"));
    }
    tpBuf = [];
  };
  const flushConsecDup = () => {
    if (lastSpan === null) return;
    const lr = work.subarray(lastSpan.start, lastSpan.contentEnd);
    parts.push(lr);
    if (lastCount >= 3) {
      parts.push(Buffer.from(`  [×${lastCount}]`, "utf8"));
    } else if (lastCount === 2) {
      parts.push(Buffer.from("\n"));
      parts.push(lr);
    }
    parts.push(Buffer.from("\n"));
    lastSpan = null;
    lastCount = 0;
  };

  for (let i = 0; i < spans.length; i++) {
    const sp = spans[i];
    const raw = work.subarray(sp.start, sp.contentEnd);
    const tr = trimAsciiSlice(raw);
    const ts = tr.toString("utf8");

    if (kind === LogKind.Pytest) {
      if (ts.startsWith("=== FAILURES ===") || ts.startsWith("=== ERRORS ===")) {
        inPytestFail = true;
      } else if (
        ts.startsWith("=== short test summary info ===") ||
        (ts.startsWith("===") && (ts.includes(" passed") || ts.includes(" failed") || ts.includes(" error")))
      ) {
        inPytestFail = false;
      }
    } else if (kind === LogKind.PyUnittest) {
      if (ts.startsWith("FAIL: ") || ts.startsWith("ERROR: ") || ts.startsWith("====================")) {
        inPytestFail = true;
      } else if (isUnittestSummary(ts)) {
        inPytestFail = false;
      }
    } else if (kind === LogKind.NodeTest && isNodeFailHeading(ts)) {
      // Failure details run to the end of the output; nothing after the heading is collapsed.
      inNodeFail = true;
    }

    const startsDiff =
      bytesStartsWith(raw, Buffer.from("diff --git ")) ||
      bytesStartsWith(raw, Buffer.from("diff --cc ")) ||
      bytesStartsWith(raw, Buffer.from("@@ -")) ||
      bytesStartsWith(raw, Buffer.from("@@@ ")) ||
      (bytesStartsWith(raw, Buffer.from("--- ")) &&
        i + 1 < spans.length &&
        bytesStartsWith(work.subarray(spans[i + 1].start, spans[i + 1].contentEnd), Buffer.from("+++ ")));

    if (startsDiff) {
      inDiffHunk = true;
    } else if (inDiffHunk && !isDiffBodyOrHeaderLine(raw)) {
      let keepBlank = false;
      if (raw.length === 0) {
        if (i < diffBlankKeepUntil) {
          keepBlank = true;
        } else {
          let j = i;
          while (j < spans.length && spans[j].contentEnd === spans[j].start) j++;
          if (j < spans.length && isDiffBodyOrHeaderLine(work.subarray(spans[j].start, spans[j].contentEnd))) {
            diffBlankKeepUntil = j;
            keepBlank = true;
          }
        }
      }
      if (!keepBlank) inDiffHunk = false;
    }

    if (inDiffHunk) {
      flushOmittedPass();
      flushTpFrames();
      flushConsecDup();
      parts.push(work.subarray(sp.start, sp.end));
      continue;
    }

    // Node spec failures and totals, and failure details other than stdlib frames, are verbatim.
    if (
      kind === LogKind.NodeTest &&
      (isNodeVerbatimLine(ts) || (inNodeFail && !isThirdPartyStackFrame(raw, tr)))
    ) {
      flushOmittedPass();
      flushTpFrames();
      flushConsecDup();
      parts.push(raw);
      parts.push(Buffer.from("\n"));
      continue;
    }

    if (shouldCollapsePassingOrProgress(kind, tr, inPytestFail, false)) {
      flushConsecDup();
      flushTpFrames();
      omittedPass++;
      continue;
    }

    if (isThirdPartyStackFrame(raw, tr)) {
      flushOmittedPass();
      flushConsecDup();
      tpBuf.push(sp);
      continue;
    }

    flushOmittedPass();
    flushTpFrames();

    if (isWarningOrDiagLine(tr)) {
      const wkey = ts;
      const existing = warnSeenIdx.get(wkey);
      if (existing !== undefined) {
        warnCounts[existing]++;
        continue;
      }
      warnSeenIdx.set(wkey, warnTexts.length);
      warnTexts.push(wkey);
      warnCounts.push(1);
      flushConsecDup();
      parts.push(raw);
      parts.push(Buffer.from("\n"));
      continue;
    }

    if (lastSpan !== null && raw.equals(work.subarray(lastSpan.start, lastSpan.contentEnd))) {
      lastCount++;
      continue;
    }
    flushConsecDup();
    lastSpan = sp;
    lastCount = 1;
  }

  flushOmittedPass();
  flushTpFrames();
  flushConsecDup();

  let dupWarnTotal = 0;
  for (const c of warnCounts) if (c > 1) dupWarnTotal++;
  if (dupWarnTotal > 0) {
    let summary = "[transfusion: deduplicated repeated warnings: ";
    let shown = 0;
    for (let wj = 0; wj < warnCounts.length && shown < 20; wj++) {
      if (warnCounts[wj] > 1) {
        if (shown > 0) summary += ", ";
        summary += `"${capQuoteText(warnTexts[wj], 140)}" ×${warnCounts[wj]}`;
        shown++;
      }
    }
    if (dupWarnTotal > shown) summary += `, ... (+${dupWarnTotal - shown} more)`;
    summary += "]\n";
    parts.push(Buffer.from(summary, "utf8"));
  }

  let outBuf = Buffer.concat(parts);
  if (origBuf.length > 0 && origBuf[origBuf.length - 1] !== 10 && outBuf.length > 0 && outBuf[outBuf.length - 1] === 10) {
    outBuf = outBuf.subarray(0, outBuf.length - 1);
  }
  const compText = outBuf.toString("utf8");
  const origLen = origBuf.length;
  const compLen = outBuf.length;
  const savesEnough =
    compLen < origLen && (cleaned.hadAnsiOrCr || compLen * 10 <= origLen * 9 || origLen - compLen >= 128);
  if (!savesEnough || isWsOnlyStr(compText)) return null;
  return { compText, passName: "logs", passVer: PIPELINE_PASS_VER, changed: true };
}

// ---------------------------------------------------------------------------
// Pass 2 — Redundant File-Read Deduplicator & Myers Unified Diff
// ---------------------------------------------------------------------------

const DiffOpKind = { Equal: 0, Delete: 1, Insert: 2 };

function buildLineSeq(buf, spans, gutter, stripGutter) {
  const n = spans.length;
  const hashes = new BigUint64Array(n);
  const cmpStarts = new Int32Array(n);
  for (let i = 0; i < n; i++) {
    const sp = spans[i];
    let start = sp.start;
    if (stripGutter && i >= gutter.firstCodeIdx && i < gutter.codeEndIdx) {
      const [ln, off] = stripLineGutter(buf.subarray(sp.start, sp.contentEnd));
      if (ln !== null) start = sp.start + off;
    }
    cmpStarts[i] = start;
    const bh = fnv1a64(buf, start, sp.contentEnd);
    const th = fnv1a64(buf, sp.contentEnd, sp.end);
    hashes[i] = (bh ^ ((th * 31n) & MASK_64)) & MASK_64;
  }
  return { spans, hashes, cmpStarts, gutter };
}

function lineSeqEq(oldB, oldS, oi, newB, newS, ni) {
  if (oldS.hashes[oi] !== newS.hashes[ni]) return false;
  const os = oldS.cmpStarts[oi];
  const oce = oldS.spans[oi].contentEnd;
  const oe = oldS.spans[oi].end;
  const ns = newS.cmpStarts[ni];
  const nce = newS.spans[ni].contentEnd;
  const ne = newS.spans[ni].end;
  return (
    oldB.subarray(os, oce).equals(newB.subarray(ns, nce)) &&
    oldB.subarray(oce, oe).equals(newB.subarray(nce, ne))
  );
}

function fileLineNumForIdx(baseLn, g, stripGutter, idx) {
  if (stripGutter && g.hasGutter) {
    return idx >= g.firstCodeIdx ? baseLn + (idx - g.firstCodeIdx) : baseLn;
  }
  return baseLn + idx;
}

function triIndex(d, k) {
  return (d * (d + 1)) / 2 + (k + d) / 2;
}

function computeMyersMiddle(oldB, oldS, newB, newS, prefixLen, aLen, bLen) {
  if (Math.abs(aLen - bLen) > MYERS_MAX_D) return null;
  const offset = MYERS_MAX_D + 1;
  const v = new Int32Array(2 * MYERS_MAX_D + 3);
  const trace = [];
  let foundD = -1;
  for (let d = 0; d <= MYERS_MAX_D; d++) {
    for (let k = -d; k <= d; k += 2) {
      let x;
      if (d === 0) {
        x = 0;
      } else if (k === -d || (k !== d && v[offset + k - 1] < v[offset + k + 1])) {
        x = v[offset + k + 1];
      } else {
        x = v[offset + k - 1] + 1;
      }
      let y = x - k;
      while (x < aLen && y < bLen && lineSeqEq(oldB, oldS, prefixLen + x, newB, newS, prefixLen + y)) {
        x++;
        y++;
      }
      v[offset + k] = x;
      trace.push(x);
      if (x >= aLen && y >= bLen) {
        foundD = d;
        break;
      }
    }
    if (foundD >= 0) break;
  }
  if (foundD < 0) return null;

  const revOps = [];
  let cx = aLen;
  let cy = bLen;
  for (let bd = foundD; bd > 0; bd--) {
    const ck = cx - cy;
    let prevK;
    if (ck === -bd) prevK = ck + 1;
    else if (ck === bd) prevK = ck - 1;
    else {
      const lx = trace[triIndex(bd - 1, ck - 1)];
      const rx = trace[triIndex(bd - 1, ck + 1)];
      prevK = lx < rx ? ck + 1 : ck - 1;
    }
    const prevX = trace[triIndex(bd - 1, prevK)];
    const prevY = prevX - prevK;
    while (cx > prevX && cy > prevY) {
      cx--;
      cy--;
      revOps.push({ kind: DiffOpKind.Equal, oldIdx: prefixLen + cx, newIdx: prefixLen + cy });
    }
    if (cx === prevX) {
      cy--;
      revOps.push({ kind: DiffOpKind.Insert, oldIdx: prefixLen + cx, newIdx: prefixLen + cy });
    } else {
      cx--;
      revOps.push({ kind: DiffOpKind.Delete, oldIdx: prefixLen + cx, newIdx: prefixLen + cy });
    }
  }
  while (cx > 0 && cy > 0) {
    cx--;
    cy--;
    revOps.push({ kind: DiffOpKind.Equal, oldIdx: prefixLen + cx, newIdx: prefixLen + cy });
  }
  revOps.reverse();
  return revOps;
}

function pushHunkLine(parts, prefixChar, buf, cmpStart, sp) {
  parts.push(Buffer.from(prefixChar));
  parts.push(buf.subarray(cmpStart, sp.contentEnd));
  if (sp.end > sp.contentEnd) {
    parts.push(buf.subarray(sp.contentEnd, sp.end));
    if (buf[sp.end - 1] !== 10) parts.push(Buffer.from("\n"));
  } else {
    parts.push(Buffer.from("\n\\ No newline at end of file\n"));
  }
}

export function dedupFileReadOpt(inp, prev) {
  if (inp.hasExplicitRange || inp.isError || inp.isMultiPart || !inp.filePath) return null;
  const newBuf = Buffer.isBuffer(inp.content) ? inp.content : Buffer.from(inp.content, "utf8");
  const newSpans = splitLineSpans(newBuf);
  const newG = detectGutter(newBuf, newSpans);

  if (prev.contentHash && prev.contentHash === inp.contentHash) {
    const firstLn = newG.hasGutter ? newG.startLine : 1;
    const lineCount = newG.hasGutter ? newG.codeLineCount : newSpans.length;
    const lastLn = lineCount > 0 ? firstLn + lineCount - 1 : firstLn;
    const h8 = shortHash8(inp.contentHash);
    const pointer = `[transfusion: unchanged since turn ${prev.turnSeen} of ${inp.filePath} (lines ${firstLn}-${lastLn}, sha256:${h8}) — refer to earlier read]`;
    if (Buffer.byteLength(pointer, "utf8") < newBuf.length) {
      return { compText: pointer, passName: "dedup_unchanged", passVer: PIPELINE_PASS_VER, changed: true };
    }
    return null;
  }

  const oldBuf = Buffer.isBuffer(prev.content) ? prev.content : Buffer.from(prev.content || "", "utf8");
  if (oldBuf.length === 0 || newBuf.length === 0) return null;
  const oldSpans = splitLineSpans(oldBuf);
  const oldG = detectGutter(oldBuf, oldSpans);
  const stripGutter = oldG.hasGutter && newG.hasGutter;

  let effOldSpans = oldSpans;
  let effNewSpans = newSpans;
  let effOldG = oldG;
  let effNewG = newG;
  if (stripGutter) {
    if (oldG.codeEndIdx === 0 || newG.codeEndIdx === 0) return null;
    const oldLeadEnd = oldSpans[oldG.firstCodeIdx].start;
    const newLeadEnd = newSpans[newG.firstCodeIdx].start;
    const oldTrailStart = oldSpans[oldG.codeEndIdx - 1].end;
    const newTrailStart = newSpans[newG.codeEndIdx - 1].end;
    if (
      !oldBuf.subarray(0, oldLeadEnd).equals(newBuf.subarray(0, newLeadEnd)) ||
      !oldBuf.subarray(oldTrailStart).equals(newBuf.subarray(newTrailStart))
    ) {
      return null;
    }
    effOldSpans = oldSpans.slice(oldG.firstCodeIdx, oldG.codeEndIdx);
    effNewSpans = newSpans.slice(newG.firstCodeIdx, newG.codeEndIdx);
    effOldG = {
      hasGutter: true,
      startLine: oldG.startLine,
      firstCodeIdx: 0,
      codeEndIdx: effOldSpans.length,
      codeLineCount: effOldSpans.length,
    };
    effNewG = {
      hasGutter: true,
      startLine: newG.startLine,
      firstCodeIdx: 0,
      codeEndIdx: effNewSpans.length,
      codeLineCount: effNewSpans.length,
    };
  }

  const oldSeq = buildLineSeq(oldBuf, effOldSpans, effOldG, stripGutter);
  const newSeq = buildLineSeq(newBuf, effNewSpans, effNewG, stripGutter);
  const n = oldSeq.spans.length;
  const m = newSeq.spans.length;
  const minNm = Math.min(n, m);

  let p = 0;
  while (p < minNm && lineSeqEq(oldBuf, oldSeq, p, newBuf, newSeq, p)) p++;
  let s = 0;
  while (p + s < minNm && lineSeqEq(oldBuf, oldSeq, n - 1 - s, newBuf, newSeq, m - 1 - s)) s++;

  if (p + s === n && p + s === m) {
    if (stripGutter && oldG.startLine !== newG.startLine) return null;
    const firstLn = newG.hasGutter ? newG.startLine : 1;
    const lineCount = newG.hasGutter ? newG.codeLineCount : m;
    const lastLn = lineCount > 0 ? firstLn + lineCount - 1 : firstLn;
    const h8 = shortHash8(inp.contentHash);
    const pointer = `[transfusion: unchanged since turn ${prev.turnSeen} of ${inp.filePath} (lines ${firstLn}-${lastLn}, sha256:${h8}) — refer to earlier read]`;
    if (Buffer.byteLength(pointer, "utf8") < newBuf.length) {
      return { compText: pointer, passName: "dedup_unchanged", passVer: PIPELINE_PASS_VER, changed: true };
    }
    return null;
  }

  const aLen = n - p - s;
  const bLen = m - p - s;
  if (aLen === 0 && bLen === 0) return null;
  let midOps;
  if (aLen === 0) {
    midOps = [];
    for (let bi = 0; bi < bLen; bi++) midOps.push({ kind: DiffOpKind.Insert, oldIdx: p, newIdx: p + bi });
  } else if (bLen === 0) {
    midOps = [];
    for (let ai = 0; ai < aLen; ai++) midOps.push({ kind: DiffOpKind.Delete, oldIdx: p + ai, newIdx: p });
  } else {
    midOps = computeMyersMiddle(oldBuf, oldSeq, newBuf, newSeq, p, aLen, bLen);
    if (!midOps) return null;
  }

  const preCtxStart = p > DIFF_CONTEXT ? p - DIFF_CONTEXT : 0;
  const fullOps = [];
  for (let pi = preCtxStart; pi < p; pi++) {
    fullOps.push({ kind: DiffOpKind.Equal, oldIdx: pi, newIdx: pi });
  }
  let added = 0;
  let removed = 0;
  for (const op of midOps) {
    if (op.kind === DiffOpKind.Insert) added++;
    else if (op.kind === DiffOpKind.Delete) removed++;
    fullOps.push(op);
  }
  if (added === 0 && removed === 0) return null;
  const maxSuf = Math.min(s, DIFF_CONTEXT);
  for (let si = 0; si < maxSuf; si++) {
    fullOps.push({ kind: DiffOpKind.Equal, oldIdx: n - s + si, newIdx: m - s + si });
  }

  const oldBaseLn = stripGutter ? oldG.startLine : 1;
  const newBaseLn = stripGutter ? newG.startLine : 1;
  const prev8 = shortHash8(prev.contentHash);
  const curr8 = shortHash8(inp.contentHash);
  const parts = [
    Buffer.from(
      `[transfusion: modified since turn ${prev.turnSeen} of ${inp.filePath} (sha256:${prev8} -> ${curr8}, +${added} -${removed} lines)]\n--- a/${inp.filePath} (turn ${prev.turnSeen})\n+++ b/${inp.filePath} (turn ${inp.turnIndex})\n`,
      "utf8",
    ),
  ];

  let opI = 0;
  const flen = fullOps.length;
  while (opI < flen) {
    while (opI < flen && fullOps[opI].kind === DiffOpKind.Equal) opI++;
    if (opI >= flen) break;
    const hStart = opI > DIFF_CONTEXT ? opI - DIFF_CONTEXT : 0;
    let lastChg = opI;
    let scan = opI + 1;
    while (scan < flen) {
      if (fullOps[scan].kind !== DiffOpKind.Equal) {
        if (scan - lastChg <= 2 * DIFF_CONTEXT + 1) lastChg = scan;
        else break;
      } else if (scan - lastChg > 2 * DIFF_CONTEXT) {
        break;
      }
      scan++;
    }
    const hEnd = Math.min(lastChg + DIFF_CONTEXT + 1, flen);
    let oldCount = 0;
    let newCount = 0;
    for (let oi = hStart; oi < hEnd; oi++) {
      const k = fullOps[oi].kind;
      if (k === DiffOpKind.Equal) {
        oldCount++;
        newCount++;
      } else if (k === DiffOpKind.Delete) oldCount++;
      else newCount++;
    }
    const oldStartLn = fileLineNumForIdx(oldBaseLn, effOldG, stripGutter, fullOps[hStart].oldIdx);
    const newStartLn = fileLineNumForIdx(newBaseLn, effNewG, stripGutter, fullOps[hStart].newIdx);
    parts.push(Buffer.from(`@@ -${oldStartLn},${oldCount} +${newStartLn},${newCount} @@\n`, "utf8"));
    for (let ej = hStart; ej < hEnd; ej++) {
      const op = fullOps[ej];
      if (op.kind === DiffOpKind.Equal) {
        pushHunkLine(parts, " ", newBuf, newSeq.cmpStarts[op.newIdx], newSeq.spans[op.newIdx]);
      } else if (op.kind === DiffOpKind.Delete) {
        pushHunkLine(parts, "-", oldBuf, oldSeq.cmpStarts[op.oldIdx], oldSeq.spans[op.oldIdx]);
      } else {
        pushHunkLine(parts, "+", newBuf, newSeq.cmpStarts[op.newIdx], newSeq.spans[op.newIdx]);
      }
    }
    opI = hEnd;
  }

  const outBuf = Buffer.concat(parts);
  const compText = outBuf.toString("utf8");
  if (outBuf.length * 100 < newBuf.length * 65 && outBuf.length + 64 < newBuf.length && !isWsOnlyStr(compText)) {
    return { compText, passName: "dedup_diff", passVer: PIPELINE_PASS_VER, changed: true };
  }
  return null;
}

// ---------------------------------------------------------------------------
// Pass 3 — Lockfile, Minified & Binary/Blob Guard
// ---------------------------------------------------------------------------

const LOCKFILE_NAMES = new Set([
  "package-lock.json",
  "npm-shrinkwrap.json",
  "pnpm-lock.yaml",
  "cargo.lock",
  "yarn.lock",
  "poetry.lock",
  "composer.lock",
  "gemfile.lock",
  "uv.lock",
  "bun.lock",
  "package.lock",
  "flake.lock",
  "go.sum",
]);

function sniffLockfileContent(buf) {
  const head = buf.subarray(0, Math.min(buf.length, 512)).toString("utf8");
  return (
    head.includes("# yarn lockfile v1") ||
    head.includes("lockfileVersion:") ||
    head.includes('"lockfileVersion"') ||
    head.includes("# This file is automatically @generated by Cargo.") ||
    (head.includes('"requires": true') && head.includes('"packages"'))
  );
}

function summarizeLockfile(inp, buf, spans) {
  let pkgCount = 0;
  let versionStr = "";
  const samples = [];
  const base = pathBasenameLower(inp.filePath || "");

  for (let i = 0; i < spans.length; i++) {
    const sp = spans[i];
    const tr = trimAsciiSlice(buf.subarray(sp.start, sp.contentEnd));
    const ts = tr.toString("utf8");
    if (!versionStr && (ts.includes("lockfileVersion") || ts.startsWith("version = "))) {
      versionStr = ts;
    }
    let isEntry = false;
    if (base === "cargo.lock" || base === "poetry.lock" || base === "uv.lock") {
      if (ts === "[[package]]") pkgCount++;
      else if (ts.startsWith('name = "') && samples.length < 12) samples.push(ts);
    } else if (base === "go.sum") {
      if (tr.length > 0) {
        pkgCount++;
        if (samples.length < 12) {
          const spIdx = ts.indexOf(" ");
          samples.push(spIdx === -1 ? ts : ts.slice(0, spIdx));
        }
      }
    } else if (base === "package-lock.json" || base === "npm-shrinkwrap.json") {
      if (ts.startsWith('"node_modules/')) {
        isEntry = true;
        pkgCount++;
      }
    } else if (base === "yarn.lock") {
      if (tr.length > 2 && buf[sp.start] !== 32 && buf[sp.start] !== 9 && buf[sp.start] !== 35 && tr[tr.length - 1] === 58) {
        isEntry = true;
        pkgCount++;
      }
    } else if (base === "pnpm-lock.yaml") {
      if ((ts.startsWith("'/") || ts.startsWith("/")) && ts.endsWith(":")) {
        isEntry = true;
        pkgCount++;
      }
    } else if (ts.startsWith('"name"') || ts.startsWith("name = ") || ts.startsWith('"node_modules/')) {
      isEntry = true;
      pkgCount++;
    }
    if (isEntry && samples.length < 12) {
      const cap = utf8FloorBoundary(tr, 64);
      samples.push(tr.subarray(0, cap).toString("utf8"));
    }
  }

  const label = inp.filePath || "lockfile";
  const h8 = inp.contentHash ? shortHash8(inp.contentHash) : sha256Short8(buf);
  let out = `[transfusion: lockfile compacted — ${label} (${spans.length} lines, ${buf.length} bytes, sha256:${h8})]\n`;
  if (versionStr) out += `version: ${versionStr}\n`;
  if (pkgCount > 0) out += `entries: ${pkgCount}\n`;
  if (samples.length > 0) {
    out += "sample entries:\n";
    for (const s of samples) out += `  - ${s}\n`;
  }
  out += "head:\n";
  for (let hi = 0; hi < Math.min(spans.length, 4); hi++) {
    const ls = buf.subarray(spans[hi].start, spans[hi].contentEnd);
    out += `  ${ls.subarray(0, utf8FloorBoundary(ls, 120)).toString("utf8")}\n`;
  }
  if (spans.length > 6) {
    out += "tail:\n";
    for (let ti = spans.length - 2; ti < spans.length; ti++) {
      const ls = buf.subarray(spans[ti].start, spans[ti].contentEnd);
      out += `  ${ls.subarray(0, utf8FloorBoundary(ls, 120)).toString("utf8")}\n`;
    }
  }
  out += "[use offset/limit to inspect specific lines]";
  return out;
}

function countLinesFast(buf) {
  if (buf.length === 0) return 0;
  let count = 0;
  let pos = 0;
  while (pos < buf.length) {
    const nl = buf.indexOf(10, pos);
    count++;
    if (nl === -1) break;
    pos = nl + 1;
  }
  return count;
}

function isBinaryBlob(buf) {
  let ctrl = 0;
  let fffd = 0;
  let i = 0;
  while (i < buf.length) {
    const c = buf[i];
    if (c >= 32 && c < 239) {
      i++;
      continue;
    }
    if (c === 0) return true;
    if (c === 27 && i + 1 < buf.length) {
      const nxt = buf[i + 1];
      if (nxt === 91) {
        i += 2;
        while (i < buf.length) {
          const fb = buf[i++];
          if (fb >= 64 && fb <= 126) break;
        }
        continue;
      } else if (nxt === 93) {
        i += 2;
        while (i < buf.length) {
          if (buf[i] === 7) {
            i++;
            break;
          }
          if (buf[i] === 27 && i + 1 < buf.length && buf[i + 1] === 92) {
            i += 2;
            break;
          }
          i++;
        }
        continue;
      } else if (nxt >= 40 && nxt <= 43) {
        i += i + 2 < buf.length ? 3 : buf.length - i;
        continue;
      } else if (nxt >= 48 && nxt <= 126) {
        i += 2;
        continue;
      }
    }
    if (c < 32 && c !== 9 && c !== 10 && c !== 13) ctrl++;
    if (c === 239 && i + 2 < buf.length && buf[i + 1] === 191 && buf[i + 2] === 189) {
      fffd++;
      i += 3;
      continue;
    }
    i++;
  }
  return ctrl * 10 > buf.length || fffd * 3 * 100 > buf.length * 15;
}

function isBase64Byte(c) {
  return (
    (c >= 65 && c <= 90) ||
    (c >= 97 && c <= 122) ||
    (c >= 48 && c <= 57) ||
    c === 43 || c === 47 || c === 61 || c === 45 || c === 95
  );
}

const B_BASE64_COMMA = Buffer.from("base64,");
const B_DATA_COLON = Buffer.from("data:");
const B_SEMI_BASE64 = Buffer.from(";base64,");

function compactInlineBase64Uris(buf) {
  if (!buf.includes(B_BASE64_COMMA)) return null;
  const parts = [];
  let pos = 0;
  let replaced = 0;
  while (pos < buf.length) {
    const dp = buf.indexOf(B_DATA_COLON, pos);
    if (dp === -1) {
      parts.push(buf.subarray(pos));
      break;
    }
    const headerEnd = dp + 5;
    const limit = Math.min(dp + 128, buf.length);
    const bp = buf.subarray(0, limit).indexOf(B_SEMI_BASE64, headerEnd);
    if (bp === -1) {
      parts.push(buf.subarray(pos, headerEnd));
      pos = headerEnd;
      continue;
    }
    const payloadStart = bp + 8;
    let pe = payloadStart;
    while (pe < buf.length && isBase64Byte(buf[pe])) pe++;
    const plen = pe - payloadStart;
    if (plen >= 512) {
      parts.push(buf.subarray(pos, payloadStart));
      const h8 = sha256Short8(buf.subarray(payloadStart, pe));
      parts.push(Buffer.from(`[transfusion: ${plen} base64 bytes omitted, sha256:${h8}]`, "utf8"));
      replaced++;
    } else {
      parts.push(buf.subarray(pos, pe));
    }
    pos = pe;
  }
  return replaced === 0 ? null : Buffer.concat(parts).toString("utf8");
}

function isPureBase64Blob(buf, lineCount) {
  if (buf.length < 2048 || lineCount === 0) return false;
  if (Math.floor(buf.length / lineCount) < 60) return false;
  let ok = 0;
  let spaces = 0;
  for (let i = 0; i < buf.length; i++) {
    const c = buf[i];
    if (c === 32) {
      spaces++;
      ok++;
    } else if (isBase64Byte(c) || c === 10 || c === 13 || c === 9) {
      ok++;
    }
  }
  return ok * 100 >= buf.length * 98 && spaces * 20 < buf.length;
}

function isSvgEligibleExt(ext) {
  return !ext || ext === ".svg" || ext === ".html" || ext === ".htm" || ext === ".xml";
}

function isProseExt(ext) {
  return ext === ".md" || ext === ".markdown" || ext === ".rst" || ext === ".txt";
}

function compactSvgPaths(buf) {
  if (buf.length < 2048 || !bytesContainsCi(buf, Buffer.from("<svg"))) return null;
  const parts = [];
  let pos = 0;
  let lastEmit = 0;
  let changed = false;
  while (pos < buf.length) {
    const c = buf[pos];
    const prevOk = pos === 0 || buf[pos - 1] === 32 || buf[pos - 1] === 9 || buf[pos - 1] === 10;
    const isDAttr =
      prevOk && pos + 3 < buf.length && c === 100 && buf[pos + 1] === 61 && (buf[pos + 2] === 34 || buf[pos + 2] === 39);
    const isPtsAttr =
      prevOk &&
      pos + 8 < buf.length &&
      matchExactAt(buf, pos, Buffer.from("points=")) &&
      (buf[pos + 7] === 34 || buf[pos + 7] === 39);
    if (isDAttr || isPtsAttr) {
      const pfxLen = isDAttr ? 3 : 8;
      const quote = buf[pos + pfxLen - 1];
      const valStart = pos + pfxLen;
      const valEnd = buf.indexOf(quote, valStart);
      if (valEnd !== -1 && valEnd - valStart >= 512) {
        parts.push(buf.subarray(lastEmit, valStart));
        parts.push(Buffer.from(`[transfusion: ${valEnd - valStart}B path data omitted]`, "utf8"));
        parts.push(buf.subarray(valEnd, valEnd + 1));
        pos = valEnd + 1;
        lastEmit = pos;
        changed = true;
        continue;
      }
    }
    pos++;
  }
  parts.push(buf.subarray(lastEmit));
  const mid = Buffer.concat(parts);
  const spans = splitLineSpans(mid);
  const shapeIndices = [];
  for (let si = 0; si < spans.length; si++) {
    const ts = trimAsciiSlice(mid.subarray(spans[si].start, spans[si].contentEnd)).toString("ascii");
    if (ts.startsWith("<path") || ts.startsWith("<polygon") || ts.startsWith("<polyline")) {
      shapeIndices.push(si);
    }
  }
  if (shapeIndices.length > 20) {
    const keepCutoffA = shapeIndices[2];
    const keepLast = shapeIndices[shapeIndices.length - 1];
    const out2 = [];
    let omitted = 0;
    let emittedMarker = false;
    for (let li = 0; li < spans.length; li++) {
      const sp = spans[li];
      const ts = trimAsciiSlice(mid.subarray(sp.start, sp.contentEnd)).toString("ascii");
      const isShape = ts.startsWith("<path") || ts.startsWith("<polygon") || ts.startsWith("<polyline");
      if (isShape && li > keepCutoffA && li < keepLast) {
        emittedMarker = true;
        omitted++;
      } else {
        if (emittedMarker && omitted > 0 && (li === keepLast || (!isShape && ts.startsWith("</svg")))) {
          out2.push(Buffer.from(`<!-- [transfusion: ${omitted} SVG path elements omitted] -->\n`, "utf8"));
          omitted = 0;
        }
        out2.push(mid.subarray(sp.start, sp.end));
      }
    }
    if (omitted > 0) {
      out2.push(Buffer.from(`<!-- [transfusion: ${omitted} SVG path elements omitted] -->\n`, "utf8"));
    }
    return Buffer.concat(out2).toString("utf8");
  }
  return changed ? mid.toString("utf8") : null;
}

function isMinifiedExt(base) {
  return (
    base.endsWith(".min.js") ||
    base.endsWith(".min.css") ||
    base.endsWith(".bundle.js") ||
    base.endsWith(".chunk.js") ||
    base.endsWith(".map")
  );
}

function isMinifiedContent(buf, lineCount) {
  if (buf.length < 2048 || lineCount === 0) return false;
  if (Math.floor(buf.length / lineCount) <= 400) return false;
  let punct = 0;
  for (let i = 0; i < buf.length; i++) {
    const c = buf[i];
    if (c === 123 || c === 125 || c === 40 || c === 41 || c === 59 || c === 61 || c === 58 || c === 44) punct++;
  }
  return punct * 100 >= buf.length * 4;
}

function safeSlicePreview(buf, start, end) {
  let s = start;
  let e = Math.min(end, buf.length);
  while (e > s && e < buf.length && (buf[e] & 0xc0) === 0x80) e--;
  while (s < e && (buf[s] & 0xc0) === 0x80) s++;
  return buf.subarray(s, e).toString("utf8");
}

function jsonKindSummary(val) {
  if (Array.isArray(val)) return `array[${val.length}]`;
  if (val !== null && typeof val === "object") return `object{${Object.keys(val).length}}`;
  if (typeof val === "string") return `string[${Buffer.byteLength(val, "utf8")}B]`;
  if (typeof val === "number") return "number";
  if (typeof val === "boolean") return "bool";
  return "null";
}

function extractUngutteredBytes(buf) {
  const spans = splitLineSpans(buf);
  const g = detectGutter(buf, spans);
  if (!g.hasGutter) return buf;
  const parts = [];
  for (let i = g.firstCodeIdx; i < g.codeEndIdx; i++) {
    const sp = spans[i];
    const [, off] = stripLineGutter(buf.subarray(sp.start, sp.contentEnd));
    parts.push(buf.subarray(sp.start + off, sp.end));
  }
  return Buffer.concat(parts);
}

function compactLargeJson(buf) {
  if (buf.length < 8192) return null;
  let trimmed = trimAsciiSlice(buf);
  if (!trimmed.length) return null;
  if (trimmed[0] !== 123 && trimmed[0] !== 91) trimmed = trimAsciiSlice(extractUngutteredBytes(buf));
  if (trimmed.length < 8192 || (trimmed[0] !== 123 && trimmed[0] !== 91)) return null;
  let parsed;
  try {
    parsed = JSON.parse(trimmed.toString("utf8"));
  } catch {
    return null;
  }
  if (Array.isArray(parsed)) {
    let out = `[transfusion: large JSON array compacted (${parsed.length} elements, ${buf.length} bytes)]\n`;
    if (parsed.length > 0 && parsed[0] !== null && typeof parsed[0] === "object" && !Array.isArray(parsed[0])) {
      const keys = Object.keys(parsed[0]).slice(0, 20);
      if (keys.length > 0) out += `element[0] keys: ${keys.join(", ")}\n`;
    }
    // Sample the original JSON spelling, including indentation and escape sequences.
    let start = 1;
    let index = 0;
    let depth = 0;
    let quoted = false;
    for (let i = 1; i < trimmed.length && index < parsed.length; i++) {
      const c = trimmed[i];
      if (quoted) {
        if (c === 92) i++;
        else if (c === 34) quoted = false;
      } else if (c === 34) quoted = true;
      else if (c === 123 || c === 91) depth++;
      else if (depth === 0 && (c === 44 || c === 93)) {
        if (index < 2 || index === parsed.length - 1) {
          const raw = trimAsciiSlice(trimmed.subarray(start, i));
          const sample = safeSlicePreview(raw, 0, 400) + (raw.length > 400 ? "..." : "");
          out += `${index < 2 ? "first" : "last"}[${index}]: ${sample}\n`;
        }
        index++;
        start = i + 1;
      } else if (c === 125 || c === 93) depth--;
    }
    out += "[use offset/limit to inspect specific lines]";
    return out;
  }
  if (parsed !== null && typeof parsed === "object") {
    const keys = Object.keys(parsed);
    let out = `[transfusion: large JSON object compacted (${keys.length} top-level keys, ${buf.length} bytes)]\n`;
    for (let i = 0; i < Math.min(keys.length, 40); i++) {
      const k = keys[i];
      out += `  "${k}": ${jsonKindSummary(parsed[k])}\n`;
    }
    if (keys.length > 40) out += `  ... (+${keys.length - 40} more keys)\n`;
    out += "[use offset/limit to inspect specific lines]";
    return out;
  }
  return null;
}

function countDelimOutsideQuotes(line, delim) {
  let inQ = false;
  let cols = 1;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (c === 34) inQ = !inQ;
    else if (c === delim && !inQ) cols++;
  }
  return cols;
}

function compactLargeCsv(buf, lineCount) {
  if (buf.length < 8192 || lineCount < 80) return null;
  let braces = 0;
  const sampleB = Math.min(buf.length, 4096);
  for (let i = 0; i < sampleB; i++) {
    if (buf[i] === 123 || buf[i] === 125) braces++;
  }
  if (braces > 8) return null;
  const firstNl = buf.indexOf(10);
  const hdrEnd = firstNl === -1 ? buf.length : firstNl > 0 && buf[firstNl - 1] === 13 ? firstNl - 1 : firstNl;
  const hdr = trimAsciiSlice(buf.subarray(0, hdrEnd));
  const commaCols = countDelimOutsideQuotes(hdr, 44);
  const tabCols = countDelimOutsideQuotes(hdr, 9);
  let delim;
  let expectedCols;
  if (tabCols >= 3 && tabCols > commaCols) {
    delim = 9;
    expectedCols = tabCols;
  } else if (commaCols >= 3) {
    delim = 44;
    expectedCols = commaCols;
  } else {
    return null;
  }
  const label = delim === 9 ? "TSV" : "CSV";
  const spans = splitLineSpans(buf);
  let checked = 0;
  let matched = 0;
  for (let ri = 1; ri < spans.length && checked < 10; ri++) {
    const tr = trimAsciiSlice(buf.subarray(spans[ri].start, spans[ri].contentEnd));
    if (tr.length > 0) {
      checked++;
      if (countDelimOutsideQuotes(tr, delim) === expectedCols) matched++;
    }
  }
  if (checked < 8 || matched < 8) return null;
  const dataRows = spans.length - 1;
  let out = `[transfusion: large ${label} compacted (${dataRows} rows x ${expectedCols} cols, ${buf.length} bytes)]\n`;
  out += buf.subarray(spans[0].start, spans[0].contentEnd).toString("utf8") + "\n";
  const headN = Math.min(spans.length, 6);
  for (let hi = 1; hi < headN; hi++) {
    out += buf.subarray(spans[hi].start, spans[hi].contentEnd).toString("utf8") + "\n";
  }
  const omitted = spans.length > 9 ? spans.length - 9 : 0;
  if (omitted > 0) out += `[... ${omitted} rows omitted ...]\n`;
  const tailS = spans.length > 3 ? spans.length - 3 : headN;
  for (let ti = tailS; ti < spans.length; ti++) {
    out += buf.subarray(spans[ti].start, spans[ti].contentEnd).toString("utf8") + "\n";
  }
  out += "[use offset/limit to inspect specific lines]";
  return out;
}

function formatMinifiedSummary(filePath, buf, lineCount) {
  const label = filePath || "minified asset";
  const avgLen = lineCount > 0 ? Math.floor(buf.length / lineCount) : buf.length;
  return (
    `[transfusion: minified/bundle file compacted — ${label} (${lineCount} lines, ${buf.length} bytes, avg ${avgLen} chars/line)]\n` +
    `head: ${safeSlicePreview(buf, 0, 300)}\n` +
    `tail: ${safeSlicePreview(buf, Math.max(0, buf.length - 200), buf.length)}\n` +
    `[use offset/limit to inspect specific lines]`
  );
}

function maybeCommitJunk(origLen, candidate) {
  const clen = Buffer.byteLength(candidate, "utf8");
  if (clen * 4 <= origLen * 3 && !isWsOnlyStr(candidate)) {
    return { compText: candidate, passName: "junk", passVer: PIPELINE_PASS_VER, changed: true };
  }
  return null;
}

export function guardJunkBlobOpt(inp) {
  const buf = Buffer.isBuffer(inp.content) ? inp.content : Buffer.from(inp.content, "utf8");
  if (inp.hasExplicitRange || buf.length < 1024) return null;
  const origLen = buf.length;
  const base = pathBasenameLower(inp.filePath || "");
  const ext = pathExtLower(inp.filePath || "");
  const isReadOrUnknown = !inp.metaKnown || isFileReadToolName(inp.toolName || "");

  if (isReadOrUnknown && (LOCKFILE_NAMES.has(base) || (!inp.filePath && sniffLockfileContent(buf)))) {
    const spans = splitLineSpans(buf);
    return maybeCommitJunk(origLen, summarizeLockfile(inp, buf, spans));
  }

  if (isBinaryBlob(buf)) {
    const h8 = inp.contentHash ? shortHash8(inp.contentHash) : sha256Short8(buf);
    const prevCap = Math.min(buf.length, 160);
    let preview = "";
    for (let i = 0; i < prevCap; i++) {
      const c = buf[i];
      preview += c >= 32 && c <= 126 ? String.fromCharCode(c) : ".";
    }
    return maybeCommitJunk(
      origLen,
      `[transfusion: binary/non-text blob compacted (${buf.length} bytes, sha256:${h8})]\npreview: ${preview}`,
    );
  }

  const b64UriOut = compactInlineBase64Uris(buf);
  if (b64UriOut !== null) return maybeCommitJunk(origLen, b64UriOut);

  const lineCount = countLinesFast(buf);
  if (isPureBase64Blob(buf, lineCount)) {
    const h8 = inp.contentHash ? shortHash8(inp.contentHash) : sha256Short8(buf);
    const approxDec = Math.floor((buf.length * 3) / 4);
    const head = safeSlicePreview(buf, 0, 64);
    const tail = safeSlicePreview(buf, Math.max(0, buf.length - 32), buf.length);
    return maybeCommitJunk(
      origLen,
      `[transfusion: base64 blob compacted (${buf.length} chars, ~${approxDec} decoded bytes, sha256:${h8})]\nhead: ${head}\ntail: ${tail}`,
    );
  }

  if (isSvgEligibleExt(ext)) {
    const svgOut = compactSvgPaths(buf);
    if (svgOut !== null) return maybeCommitJunk(origLen, svgOut);
  }

  if (buf.length >= 2048 && isMinifiedExt(base)) {
    return maybeCommitJunk(origLen, formatMinifiedSummary(inp.filePath, buf, lineCount));
  }

  const jsonOut = compactLargeJson(buf);
  if (jsonOut !== null) return maybeCommitJunk(origLen, jsonOut);

  if (buf.length >= 2048 && !isProseExt(ext) && isMinifiedContent(buf, lineCount)) {
    return maybeCommitJunk(origLen, formatMinifiedSummary(inp.filePath, buf, lineCount));
  }

  if (!isProseExt(ext)) {
    const csvOut = compactLargeCsv(buf, lineCount);
    if (csvOut !== null) return maybeCommitJunk(origLen, csvOut);
  }

  return null;
}

// ---------------------------------------------------------------------------
// Pass 4 — Line-Number-Preserving Query-Aware Code Slicer
// ---------------------------------------------------------------------------

const SliceLang = {
  Unsupported: 0,
  TsJs: 1,
  Python: 2,
  Rust: 3,
  Go: 4,
  Blood: 5,
  CCpp: 6,
};

function detectSliceLang(filePath, buf) {
  const ext = pathExtLower(filePath || "");
  if (ext) {
    if (ext === ".ts" || ext === ".tsx" || ext === ".js" || ext === ".jsx" || ext === ".mjs" || ext === ".cjs") return SliceLang.TsJs;
    if (ext === ".py" || ext === ".pyi") return SliceLang.Python;
    if (ext === ".rs") return SliceLang.Rust;
    if (ext === ".go") return SliceLang.Go;
    if (ext === ".blood" || ext === ".bl") return SliceLang.Blood;
    if (ext === ".c" || ext === ".h" || ext === ".cc" || ext === ".cpp" || ext === ".cxx" || ext === ".hpp" || ext === ".hh") return SliceLang.CCpp;
    return SliceLang.Unsupported;
  }
  const head = buf.subarray(0, Math.min(buf.length, 2048)).toString("utf8");
  if (head.includes("namespace ") && (head.includes("pub fn ") || head.includes("priv fn "))) return SliceLang.Blood;
  if (head.includes("func ") && head.includes("package ")) return SliceLang.Go;
  if (head.includes("fn ") && head.includes("->") && head.includes("let ")) return SliceLang.Rust;
  if (head.includes("def ") && head.includes("import ")) return SliceLang.Python;
  if (head.includes("function ") || head.includes("export ")) return SliceLang.TsJs;
  return SliceLang.Unsupported;
}

/** Score at which a symbol is relevant to the query and kept verbatim. */
const RELEVANT_SCORE = 35;
/** Leading / trailing code lines that are always kept verbatim. */
const HEADER_KEEP_LINES = 35;
/** Longest function or class header that is still recognised. */
const MAX_HEADER_LINES = 1024;
/** Header lines that a dropped definition keeps. Leading docs do not count. */
const DROPPED_HEAD_LINES = 12;
/** A block this long that covers half the file is searched for definitions even if it is no known container. */
const MIN_WRAPPER_LINES = 200;
const MAX_MARKER_LABELS = 256;
const TAIL_KEEP_LINES = 15;
/** Symbols starting inside the header window are kept whole up to this many lines. */
const HEADER_SYMBOL_MAX_LINES = 60;
/** Symbols this short are always kept: a marker would not save anything. */
const SMALL_SYMBOL_MAX_LINES = 6;
/** Shortest run of adjacent omitted symbols that collapses into a single marker. */
const MIN_COALESCED_SYMBOLS = 3;
const MAX_PROMOTED_CALLEES = 8;
const CALLEE_SCORE = 40;
const MAX_TEST_LABEL_LEN = 40;

const STOPWORDS = new Set([
  "the", "and", "for", "with", "this", "that", "from", "into", "file", "files",
  "line", "lines", "function", "class", "struct", "enum", "const", "let", "var",
  "pub", "priv", "return", "error", "true", "false", "null", "none", "some",
  "code", "please", "fix", "add", "update", "check", "make", "use", "using",
  "have", "has", "not", "are", "was", "were", "will", "can", "should", "would",
  "self", "def", "async", "export", "import", "string", "bool", "void", "any",
]);

const CONTROL_KEYWORDS = new Set([
  "if", "else", "for", "while", "switch", "catch", "return", "new", "do",
  "match", "loop", "try", "finally", "synchronized", "sizeof", "typeof",
  "delete", "throw", "yield", "await",
]);

function isIdentStartByte(c) {
  return (c >= 65 && c <= 90) || (c >= 97 && c <= 122) || c === 95;
}

function isIdentByte(c) {
  return isIdentStartByte(c) || (c >= 48 && c <= 57);
}

function splitIdentSubtokens(name) {
  const out = [];
  let segStart = 0;
  for (let i = 0; i <= name.length; i++) {
    const isEnd = i === name.length;
    const isUs = !isEnd && name.charCodeAt(i) === 95;
    const isCamel =
      !isEnd &&
      i > segStart &&
      name.charCodeAt(i) >= 65 &&
      name.charCodeAt(i) <= 90 &&
      name.charCodeAt(i - 1) >= 97 &&
      name.charCodeAt(i - 1) <= 122;
    if (isEnd || isUs || isCamel) {
      if (i - segStart >= 3) out.push(asciiLowerStr(name.slice(segStart, i)));
      segStart = isUs ? i + 1 : i;
    }
  }
  return out;
}

function buildQueryInfo(ctx, filePath, focused = false) {
  const constants = new Set();
  const termSet = new Set();
  const terms = [];
  const refLines = [];
  const addTerm = (raw) => {
    if (terms.length >= 128) return;
    const low = asciiLowerStr(raw);
    if (low.length < 3 || STOPWORDS.has(low)) return;
    if (!termSet.has(low)) {
      termSet.add(low);
      terms.push(low);
    }
  };
  const basename = pathBasenameLower(filePath || "");
  const sources = [ctx?.latestUserPrompt || "", ctx?.recentErrorText || "", ctx?.recentToolArgs || ""];
  for (const [index, src] of sources.entries()) {
    const text = index === 2 ? src.split("\n").filter(line =>
      line.includes(" ") || detectSliceLang(line, Buffer.alloc(0)) === SliceLang.Unsupported
    ).join("\n") : src;
    const clean = pathExtLower(basename) ? text.replaceAll(basename, (name, at) =>
      /[A-Za-z_]/.test(text[at - 1] || "") || /[A-Za-z0-9_]/.test(text[at + name.length] || "")
        ? name : " ") : text;
    const idents = clean.match(/[A-Za-z_][A-Za-z0-9_]*/g);
    if (idents) {
      for (const id of idents) {
        if (terms.length >= 128) break;
        if (id.length >= 3) {
          addTerm(id);
          if (id.includes("_") && /^[A-Z][A-Z_0-9]*$/.test(id)) constants.add(asciiLowerStr(id));
          else if (!focused || !id.includes("_")) {
            for (const sub of splitIdentSubtokens(id)) addTerm(sub);
          }
        }
      }
    }
    const lower = asciiLowerStr(src);
    if (basename) {
      let pos = 0;
      while (pos < lower.length && refLines.length < 32) {
        const idx = lower.indexOf(basename, pos);
        if (idx === -1) break;
        const after = idx + basename.length;
        if (after + 1 < lower.length && lower[after] === ":" && /[0-9]/.test(lower[after + 1])) {
          const m = lower.slice(after + 1).match(/^([0-9]{1,6})/);
          if (m) {
            const n = Number(m[1]);
            if (n > 0) refLines.push(n);
          }
        }
        pos = after;
      }
    }
    let lpos = 0;
    while (lpos < lower.length && refLines.length < 32) {
      const idx = lower.indexOf("line ", lpos);
      if (idx === -1) break;
      const m = lower.slice(idx + 5).match(/^([0-9]{1,6})/);
      if (m) {
        const n = Number(m[1]);
        if (n > 0) refLines.push(n);
      }
      lpos = idx + 5;
    }
  }
  return { terms, termSet, constants, refLines, focused };
}

function isTsRegexPrev(b) {
  return (
    b === 0 || b === 40 || b === 91 || b === 123 || b === 44 || b === 59 ||
    b === 58 || b === 61 || b === 33 || b === 38 || b === 124 || b === 63 ||
    b === 43 || b === 45 || b === 42 || b === 37 || b === 94 || b === 126 ||
    b === 60 || b === 62
  );
}

const TS_REGEX_KEYWORDS = new Set([
  "in", "of", "do", "new", "case", "void", "else", "throw", "yield",
  "await", "return", "typeof", "delete", "default", "instanceof",
]);

function isTsRegexKeywordBefore(code, slashPos) {
  let e = slashPos;
  while (e > 0 && (code[e - 1] === 32 || code[e - 1] === 9)) e--;
  if (e < 2) return false;
  let s = e;
  while (s > 0 && (isIdentByte(code[s - 1]) || code[s - 1] === 36)) s--;
  let p = s;
  while (p > 0 && (code[p - 1] === 32 || code[p - 1] === 9)) p--;
  if (p > 0 && code[p - 1] === 46) return false;
  return TS_REGEX_KEYWORDS.has(code.subarray(s, e).toString("ascii"));
}

function isCppRawPrefixOk(code, rPos) {
  if (rPos === 0 || !isIdentByte(code[rPos - 1])) return true;
  const prev = code[rPos - 1];
  if (prev === 117 || prev === 85 || prev === 76) return rPos === 1 || !isIdentByte(code[rPos - 2]);
  if (prev === 56 && rPos >= 2 && code[rPos - 2] === 117) return rPos === 2 || !isIdentByte(code[rPos - 3]);
  return false;
}

/**
 * Identifier-style label for a JS/TS test title. `rest` starts at the title's opening quote; every
 * run of non-alphanumeric characters (escapes included) becomes one `_`. Null when unclosed.
 */
function jsTestLabel(rest) {
  const quote = rest[0];
  if (quote !== '"' && quote !== "'") return null;
  let label = "";
  let pendingSep = false;
  let full = false;
  for (let i = 1; i < rest.length; i++) {
    const c = rest.charCodeAt(i);
    if (rest[i] === quote) return label || "untitled";
    if (c === 92) {
      pendingSep = true;
      i++;
    } else if (c === 95 || !isIdentByte(c)) {
      pendingSep = true;
    } else if (!full) {
      const sep = pendingSep && label ? "_" : "";
      if (label.length + sep.length + 1 > MAX_TEST_LABEL_LEN) {
        full = true;
      } else {
        label += sep + rest[i];
        pendingSep = false;
      }
    }
  }
  return null;
}

function parseTsJsTestDecl(cur) {
  for (const [prefix, kind, isContainer] of [["test(", "test", false], ["it(", "test", false], ["describe(", "describe", true]]) {
    if (cur.startsWith(prefix)) {
      const label = jsTestLabel(cur.slice(prefix.length).trimStart());
      return label === null ? null : [kind, label, isContainer];
    }
  }
  return null;
}

function isDocOrAttrLine(lang, s) {
  if (lang === SliceLang.Python) return s.startsWith("@") || s.startsWith("#");
  return (
    s.startsWith("//") ||
    s.startsWith("/*") ||
    s.startsWith("* ") ||
    s === "*" ||
    s.startsWith("*/") ||
    s.startsWith("#[") ||
    s.startsWith("@")
  );
}

/**
 * Offset just past the quote closing the literal opened at `open` on this line, or 0 when none does. It is
 * past the end of `code` when a trailing backslash continues the literal on the next line.
 */
function quotedEnd(code, open) {
  let i = open + 1;
  while (i < code.length) {
    if (code[i] === 92) {
      i += 2;
      continue;
    }
    if (code[i] === code[open]) return i + 1;
    i++;
  }
  return i > code.length ? i : 0;
}

function countIndent(code) {
  let ind = 0;
  for (const c of code) {
    if (c === 32) ind++;
    else if (c === 9) ind += 4;
    else break;
  }
  return ind;
}

function scanBraceSymbols(lang, buf, spans, firstCodeIdx, codeEndIdx, stripGutter) {
  const codeCount = codeEndIdx - firstCodeIdx;
  const infos = new Array(codeCount);
  const codeOffs = new Int32Array(codeCount);
  let inBlockComment = false;
  let blockCommentDepth = 0;
  let inRawStr = false;
  let rawHashes = 0;
  let inCppRawStr = false;
  let cppDelim = Buffer.alloc(0);
  let inTemplateStr = false;
  let templateDepth = 0;
  let inGoRawStr = false;
  let inDqStr = false;
  const tmplStack = [];
  let depth = 0;

  const nestedBc = lang === SliceLang.Rust || lang === SliceLang.Blood;
  const hasRawStr = lang === SliceLang.Rust || lang === SliceLang.Blood;
  const hasCppRaw = lang === SliceLang.CCpp;
  const hasTemplate = lang === SliceLang.TsJs;
  const hasGoRaw = lang === SliceLang.Go;
  const lifetimeSafe = lang === SliceLang.Rust || lang === SliceLang.Blood || lang === SliceLang.CCpp;

  for (let i = 0; i < codeCount; i++) {
    const sp = spans[firstCodeIdx + i];
    const line = buf.subarray(sp.start, sp.contentEnd);
    let off = 0;
    if (stripGutter) {
      const [ln, o] = stripLineGutter(line);
      if (ln !== null) off = o;
    }
    codeOffs[i] = sp.start + off;
    const code = buf.subarray(sp.start + off, sp.contentEnd);

    const depthBefore = depth;
    let firstOpenDepth = depth;
    let hasOpenBrace = false;
    let hasSemiBeforeBrace = false;
    let prevByte = 0;

    let j = 0;
    while (j < code.length) {
      if (inBlockComment) {
        if (nestedBc && code[j] === 47 && j + 1 < code.length && code[j + 1] === 42) {
          blockCommentDepth++;
          j += 2;
          continue;
        }
        if (code[j] === 42 && j + 1 < code.length && code[j + 1] === 47) {
          if (nestedBc && blockCommentDepth > 1) blockCommentDepth--;
          else {
            inBlockComment = false;
            blockCommentDepth = 0;
          }
          j += 2;
          continue;
        }
        j++;
        continue;
      }
      if (inRawStr) {
        if (code[j] === 34) {
          let h = 0;
          while (h < rawHashes && j + 1 + h < code.length && code[j + 1 + h] === 35) h++;
          if (h === rawHashes) {
            inRawStr = false;
            prevByte = 34;
            j += 1 + h;
            continue;
          }
        }
        j++;
        continue;
      }
      if (inCppRawStr) {
        if (code[j] === 41 && j + 1 + cppDelim.length < code.length) {
          let ok = true;
          for (let di = 0; di < cppDelim.length; di++) {
            if (code[j + 1 + di] !== cppDelim[di]) {
              ok = false;
              break;
            }
          }
          if (ok && code[j + 1 + cppDelim.length] === 34) {
            inCppRawStr = false;
            prevByte = 34;
            j += 2 + cppDelim.length;
            continue;
          }
        }
        j++;
        continue;
      }
      if (inTemplateStr) {
        if (code[j] === 92) {
          j += 2;
          continue;
        }
        if (code[j] === 36 && j + 1 < code.length && code[j + 1] === 123) {
          inTemplateStr = false;
          depth++;
          prevByte = 123;
          j += 2;
          continue;
        }
        if (code[j] === 96) {
          inTemplateStr = false;
          if (templateDepth > 0) {
            templateDepth--;
            tmplStack.pop();
          }
          prevByte = 96;
        }
        j++;
        continue;
      }
      // Rust and Blood string literals span lines. Others do after a trailing backslash.
      if (inDqStr) {
        if (code[j] === 92) {
          j += 2;
          continue;
        }
        if (code[j] === 34) {
          inDqStr = false;
          prevByte = 34;
        }
        j++;
        continue;
      }
      if (inGoRawStr) {
        if (code[j] === 96) {
          inGoRawStr = false;
          prevByte = 96;
        }
        j++;
        continue;
      }

      const c = code[j];
      if (c === 32 || c === 9) {
        j++;
        continue;
      }
      if (c === 47 && j + 1 < code.length && code[j + 1] === 47) break;
      if (c === 47 && j + 1 < code.length && code[j + 1] === 42) {
        inBlockComment = true;
        blockCommentDepth = 1;
        j += 2;
        continue;
      }
      if (hasTemplate && c === 47 && (j === 0 || code[j - 1] !== 60) && (isTsRegexPrev(prevByte) || isTsRegexKeywordBefore(code, j))) {
        let rj = j + 1;
        let inCls = false;
        let closedRe = false;
        while (rj < code.length) {
          const rb = code[rj];
          if (rb === 92) {
            rj += 2;
            continue;
          }
          if (rb === 91) inCls = true;
          else if (rb === 93) inCls = false;
          else if (rb === 47 && !inCls) {
            closedRe = true;
            rj++;
            break;
          }
          rj++;
        }
        if (closedRe) {
          while (rj < code.length && ((code[rj] >= 97 && code[rj] <= 122) || (code[rj] >= 65 && code[rj] <= 90))) rj++;
          prevByte = 41;
          j = rj;
          continue;
        }
      }
      if (
        hasRawStr &&
        c === 114 &&
        j + 1 < code.length &&
        (code[j + 1] === 34 || code[j + 1] === 35) &&
        (j === 0 || !isIdentByte(code[j - 1]) || ((code[j - 1] === 98 || code[j - 1] === 99) && (j === 1 || !isIdentByte(code[j - 2]))))
      ) {
        let hp = j + 1;
        let h = 0;
        while (hp < code.length && code[hp] === 35 && h < 16) {
          h++;
          hp++;
        }
        if (hp < code.length && code[hp] === 34) {
          inRawStr = true;
          rawHashes = h;
          j = hp + 1;
          continue;
        }
      }
      if (hasCppRaw && c === 82 && j + 2 < code.length && code[j + 1] === 34 && isCppRawPrefixOk(code, j)) {
        let dp = j + 2;
        const startD = dp;
        let okD = true;
        let foundLp = false;
        while (dp < code.length) {
          const db = code[dp];
          if (db === 40) {
            foundLp = true;
            break;
          }
          if (dp - startD >= 16 || db === 32 || db === 9 || db === 41 || db === 92) {
            okD = false;
            break;
          }
          dp++;
        }
        if (okD && foundLp) {
          cppDelim = code.subarray(startD, dp);
          inCppRawStr = true;
          j = dp + 1;
          continue;
        }
      }
      if (hasTemplate && c === 96) {
        if (templateDepth >= MAX_TEMPLATE_DEPTH) return [[], false];
        tmplStack.push(depth);
        templateDepth++;
        inTemplateStr = true;
        j++;
        continue;
      }
      if (hasGoRaw && c === 96) {
        inGoRawStr = true;
        j++;
        continue;
      }
      if (c === 34) {
        const end = quotedEnd(code, j);
        prevByte = 34;
        if (end > 0 && end <= code.length) {
          j = end;
        } else if (nestedBc || end > code.length) {
          inDqStr = true;
          j = code.length;
        } else if (hasTemplate) {
          j++; // A lone quote in JSX text, not a string.
        } else {
          j = code.length;
        }
        continue;
      }
      if (c === 39) {
        if (lifetimeSafe) {
          const lim = Math.min(j + 12, code.length);
          let k = j + 1;
          let closed = false;
          if (k < code.length && code[k] === 92) {
            k += 2;
            while (k < lim) {
              if (code[k] === 39) {
                j = k + 1;
                closed = true;
                break;
              }
              k++;
            }
          } else if (k + 1 < code.length && code[k + 1] === 39) {
            j = k + 2;
            closed = true;
          }
          prevByte = 39;
          if (!closed) j++;
          continue;
        } else {
          j = quotedEnd(code, j) || (hasTemplate ? j + 1 : code.length);
          prevByte = 39;
          continue;
        }
      }
      if (c === 59 && !hasOpenBrace) hasSemiBeforeBrace = true;
      if (c === 123) {
        if (!hasOpenBrace) {
          hasOpenBrace = true;
          firstOpenDepth = depth;
        }
        depth++;
      } else if (c === 125 && depth > 0) {
        depth--;
        if (hasTemplate && templateDepth > 0 && depth === tmplStack[templateDepth - 1]) {
          inTemplateStr = true;
          prevByte = 125;
          j++;
          continue;
        }
      }
      prevByte = c;
      j++;
    }
    infos[i] = { depthBefore, depthAfter: depth, firstOpenDepth, hasOpenBrace, hasSemiBeforeBrace };
  }

  if (depth !== 0 || inBlockComment || inRawStr || inCppRawStr || inTemplateStr || templateDepth !== 0 || inGoRawStr || inDqStr) {
    return [[], false];
  }

  const readIdent = (s) => {
    const m = s.match(/^\s*([A-Za-z_][A-Za-z0-9_]*)/);
    return m ? [m[1], m[0].length] : ["", 0];
  };

  const parseDecl = (trStr, insideClass, afterType) => {
    if (lang === SliceLang.Rust || lang === SliceLang.Blood) {
      let cur = trStr;
      for (let n = 0; n < 6; n++) {
        let m;
        if ((m = cur.match(/^(?:pub\([^)]*\)|pub|priv|async|unsafe|const|default|extern "[^"]*")\s+/))) {
          cur = cur.slice(m[0].length).trimStart();
        } else break;
      }
      if (cur.startsWith("fn ")) {
        const [name] = readIdent(cur.slice(3));
        if (name) return ["fn", name, false];
      }
      if (cur.startsWith("struct ")) {
        const [name] = readIdent(cur.slice(7));
        if (name) return ["struct", name, false];
      }
      if (cur.startsWith("enum ")) {
        const [name] = readIdent(cur.slice(5));
        if (name) return ["enum", name, false];
      }
      if (cur.startsWith("trait ")) {
        const [name] = readIdent(cur.slice(6));
        if (name) return ["trait", name, true];
      }
      if (cur.startsWith("impl ") || cur.startsWith("impl<")) {
        let tail = cur.slice(4);
        if (tail.startsWith("<")) {
          const gt = tail.indexOf(">");
          if (gt !== -1) tail = tail.slice(gt + 1);
        }
        const forIdx = tail.indexOf(" for ");
        if (forIdx !== -1) tail = tail.slice(forIdx + 5);
        const [name] = readIdent(tail);
        return ["impl", name || "impl", true];
      }
      if (cur.startsWith("mod ")) {
        const [name] = readIdent(cur.slice(4));
        if (name) return ["mod", name, true];
      }
      if (cur.startsWith('test "')) {
        const q2 = cur.indexOf('"', 6);
        if (q2 > 6) return ["test", cur.slice(6, q2), false];
      }
      return null;
    }
    if (lang === SliceLang.TsJs) {
      let cur = trStr;
      for (let n = 0; n < 6; n++) {
        let m;
        if ((m = cur.match(/^(?:export|default|declare|async|public|private|protected|static|readonly|override|abstract)\s+/))) {
          cur = cur.slice(m[0].length).trimStart();
        } else break;
      }
      if (cur.startsWith("function ") || cur.startsWith("function* ")) {
        const [name] = readIdent(cur.slice(cur.indexOf(" ") + 1));
        if (name) return ["function", name, false];
      }
      if (cur.startsWith("class ")) {
        const [name] = readIdent(cur.slice(6));
        if (name) return ["class", name, true];
      }
      if (cur.startsWith("interface ")) {
        const [name] = readIdent(cur.slice(10));
        if (name) return ["interface", name, true];
      }
      if (cur.startsWith("type ") && cur.includes("=")) {
        const [name] = readIdent(cur.slice(5));
        if (name) return ["type", name, false];
      }
      const vm = cur.match(/^(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*).*=>\s*(\{?)/);
      if (vm) {
        const arIdx = cur.indexOf("=>");
        const afterAr = cur.slice(arIdx + 2).trimStart();
        if (!afterAr || afterAr[0] === "{") return ["fn", vm[1], false];
      }
      // Arrow function whose parameters wrap: const NAME: TYPE = (
      const wm = cur.match(/^(?:const|let|var)\s+([A-Za-z_][A-Za-z0-9_]*).*? = \s*(?:async\s+)?(\(.*)$/);
      if (wm && "(,".includes(wm[2].at(-1))) return ["arrow", wm[1], false];
      // `exports.name = function (...) {` or `Type.prototype.name = (...) => {`
      const eq = cur.indexOf(" = ");
      if (eq !== -1) {
        const value = cur.slice(eq + 3).trim().replace(/^async\s+/, "");
        const target = cur.slice(0, eq).match(/(^|.)([A-Za-z_][A-Za-z0-9_]*)$/);
        if ((value.startsWith("function") || (value.startsWith("(") && value.includes("=> {"))) && target && (!target[1] || target[1] === ".")) {
          return ["fn", target[2], false];
        }
      }
      // test("...") / it("...") / describe("...") blocks (the caller requires an opening '{')
      if (!insideClass) return parseTsJsTestDecl(cur);
      let mc = cur;
      if (mc.startsWith("get ") || mc.startsWith("set ")) mc = mc.slice(4).trimStart();
      const [name, after] = readIdent(mc);
      if (name && !CONTROL_KEYWORDS.has(name)) {
        const rest = mc.slice(after).trimStart();
        if (rest.startsWith("(") || rest.startsWith("<")) return ["method", name, false];
      }
      return null;
    }
    if (lang === SliceLang.Go) {
      if (trStr.startsWith("func ")) {
        let rest = trStr.slice(5).trimStart();
        if (rest.startsWith("(")) {
          const cp = rest.indexOf(")");
          if (cp !== -1) rest = rest.slice(cp + 1);
        }
        const [name] = readIdent(rest);
        if (name) return ["func", name, false];
      }
      if (trStr.startsWith("type ")) {
        const [name, after] = readIdent(trStr.slice(5));
        const tail = trStr.slice(5 + after).trimStart();
        if (name && tail.startsWith("struct")) return ["struct", name, false];
        if (name && tail.startsWith("interface")) return ["interface", name, true];
      }
      return null;
    }
    if (lang === SliceLang.CCpp) {
      if (trStr.startsWith("namespace ")) {
        const [name] = readIdent(trStr.slice(10));
        return ["namespace", name || "anon", true];
      }
      if (trStr.startsWith("class ") && !trStr.includes(";")) {
        const [name] = readIdent(trStr.slice(6));
        if (name) return ["class", name, true];
      }
      if (trStr.startsWith("struct ") && !trStr.includes(";")) {
        const [name] = readIdent(trStr.slice(7));
        if (name) return ["struct", name, false];
      }
      const lp = trStr.indexOf("(");
      const wraps = "(,".includes(trStr.at(-1)) && !trStr.slice(0, lp).includes("=");
      if (lp > 0 && (trStr.indexOf(")", lp) !== -1 || wraps) && !trStr.startsWith("#") && !trStr.startsWith("typedef ")) {
        const m = trStr.slice(0, lp).match(/([A-Za-z0-9_]+) *$/);
        if (m && (m.index > 0 || afterType) && !CONTROL_KEYWORDS.has(m[1])) return ["fn", m[1], false];
      }
    }
    return null;
  };

  const isDocOrAttr = (s) => isDocOrAttrLine(lang, s);

  const looksLikeDeclStart = (s) => {
    if (lang === SliceLang.Rust || lang === SliceLang.Blood) {
      return /^(?:pub |pub\(|priv |async |unsafe |const |extern |static |type |use |fn |struct |enum |impl |trait |mod |test ")/.test(s);
    }
    if (lang === SliceLang.TsJs) {
      return /^(?:export |declare |abstract |import |module\.exports|describe\(|it\(|test\(|function |async function |class |interface |type |const |let |var )/.test(s);
    }
    if (lang === SliceLang.Go) return /^(?:func |type |var |const |import |package )/.test(s);
    if (lang === SliceLang.CCpp) {
      return /^(?:namespace |class |struct |static |extern |typedef |template|using |inline |constexpr |virtual |enum )/.test(s);
    }
    return false;
  };

  const attachLeadingDocs = (startIdx) => {
    let cur = startIdx;
    while (cur > 0) {
      const prev = cur - 1;
      const sp = spans[prev];
      let line = buf.subarray(sp.start, sp.contentEnd);
      if (stripGutter) {
        const [ln, off] = stripLineGutter(line);
        if (ln !== null) line = line.subarray(off);
      }
      if (isDocOrAttr(trimAsciiSlice(line).toString("utf8"))) cur = prev;
      else break;
    }
    return cur;
  };

  const symbols = [];
  const containerEndStack = [];
  const containerIsClassStack = [];
  const containerNameStack = [];
  const containerDepthStack = [];

  const isWrapper = (lines) => lines >= MIN_WRAPPER_LINES && lines * 2 >= codeCount;
  const lineText = (rel) => trimAsciiSlice(buf.subarray(codeOffs[rel], spans[firstCodeIdx + rel].contentEnd)).toString("utf8");
  /** True when the line above holds only a C return type, as in `static int` above `name(args)`. */
  const followsReturnType = (rel) => {
    if (lang !== SliceLang.CCpp || rel <= 0) return false;
    const above = lineText(rel - 1);
    return /^[A-Za-z_$][A-Za-z0-9_$ \t*&:<>]*$/.test(above) && !above.endsWith(":") && above !== "else" && above !== "do";
  };
  for (let li = 0; li < codeCount; ) {
    const absLi = firstCodeIdx + li;
    while (containerEndStack.length > 0 && absLi > containerEndStack[containerEndStack.length - 1]) {
      containerEndStack.pop();
      containerIsClassStack.pop();
      containerNameStack.pop();
      containerDepthStack.pop();
    }
    const info = infos[li];
    const inContainer = containerEndStack.length > 0;
    if (info.depthBefore === 0 || (inContainer && info.depthBefore === containerDepthStack.at(-1) + 1)) {
      const trStr = trimAsciiSlice(buf.subarray(codeOffs[li], spans[absLi].contentEnd)).toString("utf8");
      if (trStr && !isDocOrAttr(trStr)) {
        const insideClass = containerIsClassStack.length > 0 && containerIsClassStack[containerIsClassStack.length - 1];
        const curContainer = containerNameStack.length > 0 ? containerNameStack[containerNameStack.length - 1] : "";
        const decl = parseDecl(trStr, insideClass, followsReturnType(li));
        if (decl) {
          const [kindLabel, name, isContainer] = decl;
          let sigEndRel = li;
          let foundOpen = false;
          let openDepth = info.depthBefore;
          let aborted = false;
          const maxLook = kindLabel === "type" ? 2 : MAX_HEADER_LINES;
          const lookLim = Math.min(li + maxLook, codeCount);
          // Braces inside an open parameter list are types or defaults, not the body. Test blocks are the
          // exception: their body sits inside the call's own parentheses.
          const inCall = kindLabel === "test" || kindLabel === "describe";
          const declIndent = countIndent(buf.subarray(codeOffs[li], spans[absLi].contentEnd));
          let pdepth = 0;
          let fallback = -1;
          for (let look = li; look < lookLim; look++) {
            const liInfo = infos[look];
            const lCode = buf.subarray(codeOffs[look], spans[firstCodeIdx + look].contentEnd);
            const lTr = trimAsciiSlice(lCode).toString("utf8");
            if (look > li && liInfo.depthBefore === info.depthBefore && (pdepth <= 0 || countIndent(lCode) <= declIndent) && looksLikeDeclStart(lTr)) {
              aborted = true;
              break;
            }
            for (const ch of lTr) {
              if (ch === "(") pdepth++;
              else if (ch === ")") pdepth--;
            }
            if (liInfo.hasOpenBrace) {
              if (kindLabel === "arrow" && pdepth <= 0 && !lTr.includes("=>")) {
                aborted = true;
                break;
              }
              if (inCall || pdepth <= 0) {
                sigEndRel = look;
                openDepth = look === li ? liInfo.firstOpenDepth : info.depthBefore;
                foundOpen = true;
                break;
              }
              if (fallback === -1) fallback = look;
            }
            if (pdepth <= 0 && (liInfo.hasSemiBeforeBrace || (lang === SliceLang.Go && kindLabel === "func"))) {
              aborted = true;
              break;
            }
          }
          if (!foundOpen && kindLabel !== "arrow" && fallback !== -1) {
            // Parentheses never balanced, so take the first brace after the name.
            sigEndRel = fallback;
            openDepth = infos[fallback].firstOpenDepth;
            foundOpen = true;
            aborted = false;
          }
          if (foundOpen && !aborted) {
            let bodyEndRel = sigEndRel;
            for (let scan = sigEndRel; scan < codeCount; scan++) {
              bodyEndRel = scan;
              if (infos[scan].depthAfter <= openDepth) break;
            }
            let sigStartAbs = attachLeadingDocs(kindLabel === "fn" && followsReturnType(li) ? absLi - 1 : absLi);
            const nests = isContainer || isWrapper(bodyEndRel - li + 1);
            if (sigStartAbs < firstCodeIdx) sigStartAbs = firstCodeIdx;
            const sigEndAbs = firstCodeIdx + sigEndRel;
            const bodyEndAbs = firstCodeIdx + bodyEndRel;
            symbols.push({
              name,
              kindLabel: kindLabel === "arrow" ? "fn" : kindLabel,
              containerName: curContainer,
              sigStart: sigStartAbs,
              decl: absLi,
              sigEnd: sigEndAbs,
              bodyStart: sigEndAbs,
              bodyEnd: bodyEndAbs,
              isContainer: nests,
              score: 0,
            });
            if (nests && bodyEndRel > sigEndRel) {
              containerEndStack.push(bodyEndAbs);
              containerIsClassStack.push(kindLabel === "class");
              containerNameStack.push(name);
              containerDepthStack.push(openDepth);
              li = sigEndRel + 1;
              continue;
            }
            li = bodyEndRel + 1;
            continue;
          }
        } else if (info.depthAfter > info.depthBefore && (codeCount - li) * 2 >= codeCount) {
          let endRel = li;
          while (endRel + 1 < codeCount && infos[endRel].depthAfter > info.depthBefore) endRel++;
          if (isWrapper(endRel - li + 1)) {
            containerEndStack.push(firstCodeIdx + endRel);
            containerIsClassStack.push(false);
            containerNameStack.push("");
            containerDepthStack.push(info.depthAfter - 1);
          }
        }
      }
    }
    li++;
  }
  return [symbols, true];
}

function scanPythonSymbols(buf, spans, firstCodeIdx, codeEndIdx, stripGutter) {
  const codeCount = codeEndIdx - firstCodeIdx;
  const indents = new Int32Array(codeCount);
  const isBlank = new Uint8Array(codeCount);
  const inTripleState = new Uint8Array(codeCount);
  const offs = new Int32Array(codeCount);
  let inTriple = false;
  let tripleByte = 0;

  for (let i = 0; i < codeCount; i++) {
    const sp = spans[firstCodeIdx + i];
    const line = buf.subarray(sp.start, sp.contentEnd);
    let off = 0;
    if (stripGutter) {
      const [ln, o] = stripLineGutter(line);
      if (ln !== null) off = o;
    }
    offs[i] = sp.start + off;
    const code = buf.subarray(sp.start + off, sp.contentEnd);
    let ind = 0;
    for (let k = 0; k < code.length; k++) {
      if (code[k] === 32) ind++;
      else if (code[k] === 9) ind += 4;
      else break;
    }
    indents[i] = ind;
    const tr = trimAsciiSlice(code);
    isBlank[i] = tr.length === 0 || tr[0] === 35 ? 1 : 0;
    inTripleState[i] = inTriple ? 1 : 0;

    let j = 0;
    while (j < code.length) {
      if (!inTriple && code[j] === 35) break;
      if (code[j] === 92) {
        j += 2;
        continue;
      }
      if (j + 2 < code.length && (code[j] === 34 || code[j] === 39) && code[j + 1] === code[j] && code[j + 2] === code[j]) {
        if (!inTriple) {
          inTriple = true;
          tripleByte = code[j];
        } else if (code[j] === tripleByte) {
          inTriple = false;
          tripleByte = 0;
        }
        j += 3;
        continue;
      }
      if (!inTriple && (code[j] === 34 || code[j] === 39)) {
        const q = code[j++];
        while (j < code.length) {
          if (code[j] === 92) {
            j += 2;
            continue;
          }
          if (code[j++] === q) break;
        }
        continue;
      }
      j++;
    }
  }
  if (inTriple) return [[], false];

  const symbols = [];
  // Enclosing classes, outermost first. Function bodies are skipped, so any `def` reached is a member of the
  // innermost class or sits at module level, possibly under `if` or `try`.
  const classes = [];
  for (let li = 0; li < codeCount; ) {
    if (inTripleState[li] || isBlank[li]) {
      li++;
      continue;
    }
    const ind = indents[li];
    while (classes.length > 0 && ind <= classes.at(-1).indent) classes.pop();
    const trStr = trimAsciiSlice(buf.subarray(offs[li], spans[firstCodeIdx + li].contentEnd)).toString("utf8");
    let m;
    let decl = null;
    if ((m = trStr.match(/^(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)/))) decl = ["def", m[1], false];
    else if ((m = trStr.match(/^class\s+([A-Za-z_][A-Za-z0-9_]*)/))) decl = ["class", m[1], true];

    if (decl) {
      const [kindLabel, name, isContainer] = decl;
      let sigEndRel = li;
      let foundColon = false;
      let hasInline = false;
      let pdepth = 0;
      let triple = 0;
      for (let scanSig = li; scanSig < Math.min(li + MAX_HEADER_LINES, codeCount); scanSig++) {
        const sTr = trimAsciiSlice(buf.subarray(offs[scanSig], spans[firstCodeIdx + scanSig].contentEnd));
        let inQ = 0;
        for (let ci = 0; ci < sTr.length; ci++) {
          const ch = sTr[ci];
          const tripled = ci + 2 < sTr.length && sTr[ci + 1] === ch && sTr[ci + 2] === ch;
          if (triple) {
            if (ch === triple && tripled) {
              triple = 0;
              ci += 2;
            } else if (ch === 92) {
              ci++;
            }
            continue;
          }
          if (inQ) {
            if (ch === 92) {
              ci++;
              continue;
            }
            if (ch === inQ) inQ = 0;
            continue;
          }
          if (ch === 35) break;
          if (ch === 34 || ch === 39) {
            if (tripled) {
              triple = ch;
              ci += 2;
              continue;
            }
            inQ = ch;
            continue;
          }
          if (ch === 40 || ch === 91 || ch === 123) pdepth++;
          else if ((ch === 41 || ch === 93 || ch === 125) && pdepth > 0) pdepth--;
          else if (ch === 58 && pdepth === 0) {
            foundColon = true;
            let k = ci + 1;
            while (k < sTr.length && (sTr[k] === 32 || sTr[k] === 9)) k++;
            hasInline = k < sTr.length && sTr[k] !== 35;
            break;
          }
        }
        sigEndRel = scanSig;
        if (foundColon) break;
      }
      if (!foundColon) {
        li++;
        continue;
      }
      let bodyEndRel = sigEndRel;
      if (!hasInline) {
        for (let scan = sigEndRel + 1; scan < codeCount; scan++) {
          if (!inTripleState[scan] && !isBlank[scan] && indents[scan] <= ind) break;
          if (!isBlank[scan]) bodyEndRel = scan;
        }
      }
      let sigStartAbs = firstCodeIdx + li;
      while (sigStartAbs > firstCodeIdx) {
        const prev = sigStartAbs - 1;
        let line = buf.subarray(spans[prev].start, spans[prev].contentEnd);
        if (stripGutter) {
          const [ln, off] = stripLineGutter(line);
          if (ln !== null) line = line.subarray(off);
        }
        const ptr = trimAsciiSlice(line);
        if (ptr.length > 0 && (ptr[0] === 64 || ptr[0] === 35)) sigStartAbs = prev;
        else break;
      }
      symbols.push({
        name,
        kindLabel,
        containerName: classes.length > 0 && !isContainer ? classes.at(-1).name : "",
        sigStart: sigStartAbs,
        decl: firstCodeIdx + li,
        sigEnd: firstCodeIdx + sigEndRel,
        bodyStart: firstCodeIdx + sigEndRel,
        bodyEnd: firstCodeIdx + bodyEndRel,
        isContainer,
        score: 0,
      });
      if (isContainer && !hasInline) {
        classes.push({ name, indent: ind });
        li = sigEndRel + 1;
        continue;
      }
      li = bodyEndRel + 1;
      continue;
    }
    li++;
  }
  return [symbols, true];
}

/** `exactPts` when the whole name is a query term, plus `subPts` per snake/camel segment that is one. */
function scoreNameTerms(name, q, exactPts, subPts) {
  if (q.termSet.size === 0 || !name) return 0;
  let score = q.termSet.has(asciiLowerStr(name)) ? exactPts : 0;
  for (const sub of splitIdentSubtokens(name)) {
    if (q.termSet.has(sub)) score += subPts;
  }
  return score;
}

function scoreSymbol(sym, buf, spans, lineNums, q) {
  if (sym.isContainer) return 0;
  // A query naming a class/impl is about its methods too, at a lower weight than their own names.
  let score = scoreNameTerms(sym.name, q, 100, q.focused ? 10 : 35) + scoreNameTerms(sym.containerName, q, 50, 20);
  const sLn = lineNums[sym.sigStart];
  const eLn = lineNums[sym.bodyEnd];
  for (const rl of q.refLines) {
    if (rl >= sLn && rl <= eLn) {
      score += 120;
      break;
    }
  }
  if (score < RELEVANT_SCORE && q.termSet.size > 0 && sym.bodyEnd > sym.bodyStart) {
    let bodyScore = 0;
    const seen = new Set();
    const startByte = spans[sym.bodyStart].start;
    const endByte = spans[sym.bodyEnd].contentEnd;
    let i = startByte;
    while (i < endByte && score + bodyScore < RELEVANT_SCORE) {
      if (isIdentStartByte(buf[i])) {
        const st = i++;
        while (i < endByte && isIdentByte(buf[i])) i++;
        const tok = asciiLowerStr(buf.subarray(st, i).toString("ascii"));
        if (q.termSet.has(tok) && !seen.has(tok)) {
          seen.add(tok);
          bodyScore += q.constants.has(tok) ? RELEVANT_SCORE : (q.focused ? 5 : 15);
        }
      } else {
        i++;
      }
    }
    score += bodyScore;
  }
  return score;
}

function symbolLineCount(sym) {
  return sym.bodyEnd - sym.sigStart + 1;
}

/**
 * True when the symbol is kept whatever its score: too short to be worth a marker, or starting
 * inside the header window and small enough to keep whole rather than bisect.
 */
function isAlwaysKeptSymbol(sym, hdrKeepEnd) {
  const n = symbolLineCount(sym);
  return (
    n <= SMALL_SYMBOL_MAX_LINES ||
    sym.bodyEnd <= sym.sigEnd ||
    (sym.sigStart < hdrKeepEnd && n <= HEADER_SYMBOL_MAX_LINES)
  );
}

/**
 * Promotes would-be-omitted symbols that a relevant symbol's body names. One hop only (promoted
 * symbols are not scanned), and only the first `MAX_PROMOTED_CALLEES` in declaration order.
 * Identifiers match exactly, or ignoring ASCII case from 4 bytes up.
 */
function promoteLocalCallees(symbols, buf, spans, hdrKeepEnd) {
  const candidates = [];
  const byLowerName = new Map();
  for (const sym of symbols) {
    // Test titles are labels, not names that code can call.
    if (
      !sym.isContainer &&
      sym.score < RELEVANT_SCORE &&
      sym.name.length >= 3 &&
      sym.kindLabel !== "test" &&
      !isAlwaysKeptSymbol(sym, hdrKeepEnd)
    ) {
      candidates.push(sym);
      const low = asciiLowerStr(sym.name);
      if (!byLowerName.has(low)) byLowerName.set(low, []);
      byLowerName.get(low).push(sym);
    }
  }
  if (candidates.length === 0) return;

  const called = new Set();
  for (const sym of symbols) {
    if (sym.isContainer || sym.score < RELEVANT_SCORE) continue;
    const endByte = spans[sym.bodyEnd].contentEnd;
    let i = spans[sym.bodyStart].start;
    while (i < endByte) {
      if (!isIdentStartByte(buf[i])) {
        i++;
        continue;
      }
      const st = i++;
      while (i < endByte && isIdentByte(buf[i])) i++;
      const tok = buf.toString("latin1", st, i);
      for (const cand of byLowerName.get(asciiLowerStr(tok)) || []) {
        if (cand.name === tok || cand.name.length >= 4) called.add(cand);
      }
    }
  }

  let promoted = 0;
  for (const cand of candidates) {
    if (promoted >= MAX_PROMOTED_CALLEES) break;
    if (called.has(cand)) {
      cand.score += CALLEE_SCORE;
      promoted++;
    }
  }
}

const BALANCED_MIN_SLICE_SAVINGS = 16384;
const NEAR_TIER_MIN_SLICE_SAVINGS = 4096;
/** Models with a higher price for long prompts, as in src/metrics/pricing.blood. */
const LONG_PROMPT_TIERS = new Map([["claude-haiku-5-5", 100_000], ...(
  "gpt-6.3-astra gpt-6.2-astra gpt-6-astra gpt-6.2-sol gpt-6.1-sol gpt-6-sol gpt-6.1-terra gpt-6-luna " +
  "gpt-5.6-sol gpt-5.6 gpt-5.6-terra gpt-5.6-luna gpt-5.5 gpt-5.4 gpt-5.5-pro gpt-5.4-pro"
).split(" ").map((model) => [model, 272_000])]);

/** Smaller cuts count while a session is on its way to its model's long-prompt price. */
function sliceFloor(bodyBytes, model) {
  const tier = LONG_PROMPT_TIERS.get(String(model ?? "").replace(/-(?:\d{8}|\d{4}-\d\d-\d\d)$/, "")) ?? 0;
  const tokens = Math.floor((bodyBytes * 2) / 7);
  return tokens >= tier / 2 && tokens < tier ? NEAR_TIER_MIN_SLICE_SAVINGS : BALANCED_MIN_SLICE_SAVINGS;
}

function promptQuotesSymbol(prompt, symbols) {
  for (const [, span] of prompt.matchAll(/`([^`]*)`/g)) {
    const name = span.match(/([A-Za-z0-9_]*)(?:\(\))?$/)[1];
    if (name.length >= 3 && symbols.some((sym) => !sym.isContainer && sym.name === name)) return true;
  }
  return false;
}

export function sliceCodeQueryAwareOpt(inp, ctx) {
  if (inp.hasExplicitRange || inp.isError || inp.isMultiPart) return null;
  const buf = Buffer.isBuffer(inp.content) ? inp.content : Buffer.from(inp.content, "utf8");
  const lang = detectSliceLang(inp.filePath || "", buf);
  if (lang === SliceLang.Unsupported) return null;

  const spans = splitLineSpans(buf);
  const gutter = detectGutter(buf, spans);
  const firstCodeIdx = gutter.hasGutter ? gutter.firstCodeIdx : 0;
  const codeEndIdx = gutter.hasGutter ? gutter.codeEndIdx : spans.length;
  const codeCount = codeEndIdx - firstCodeIdx;
  if (codeCount <= 250) return null;

  const lineNums = new Int32Array(spans.length);
  const codeStarts = new Int32Array(spans.length);
  const baseLn = gutter.hasGutter ? gutter.startLine : 1;
  for (let li = 0; li < spans.length; li++) {
    codeStarts[li] = spans[li].start;
    if (gutter.hasGutter && li >= firstCodeIdx && li < codeEndIdx) {
      const [ln, off] = stripLineGutter(buf.subarray(spans[li].start, spans[li].contentEnd));
      if (ln !== null) codeStarts[li] += off;
      lineNums[li] = ln !== null ? ln : baseLn + (li - firstCodeIdx);
    } else if (gutter.hasGutter && li < firstCodeIdx) {
      lineNums[li] = baseLn;
    } else {
      lineNums[li] = baseLn + (li - firstCodeIdx);
    }
  }

  const [symbols, ok] =
    lang === SliceLang.Python
      ? scanPythonSymbols(buf, spans, firstCodeIdx, codeEndIdx, gutter.hasGutter)
      : scanBraceSymbols(lang, buf, spans, firstCodeIdx, codeEndIdx, gutter.hasGutter);
  if (!ok || symbols.length < 3) return null;

  let q = buildQueryInfo(ctx, inp.filePath || "");
  if (q.terms.some(t => t.includes("_") && !q.constants.has(t)) && symbols.some(sym =>
    !sym.isContainer && sym.name.includes("_") && q.termSet.has(asciiLowerStr(sym.name)))) {
    q = buildQueryInfo(ctx, inp.filePath || "", true);
  }
  if (!q.focused && promptQuotesSymbol(ctx?.latestUserPrompt || "", symbols)) {
    q = buildQueryInfo(ctx, inp.filePath || "", true);
  }
  let anyRelevant = false;
  for (const sym of symbols) {
    sym.score = scoreSymbol(sym, buf, spans, lineNums, q);
    if (!sym.isContainer && sym.score >= RELEVANT_SCORE) anyRelevant = true;
  }

  // Always-kept windows: top header/imports and the file footer (exports, `main` guards).
  const hdrKeepEnd = Math.min(firstCodeIdx + HEADER_KEEP_LINES, codeEndIdx);
  const tailKeepStart = Math.max(codeEndIdx - TAIL_KEEP_LINES, firstCodeIdx);
  if (anyRelevant) promoteLocalCallees(symbols, buf, spans, hdrKeepEnd);

  const keep = new Uint8Array(spans.length);
  keep.fill(1);
  const nonContainer = symbols.filter((sym) => !sym.isContainer);
  const ncLen = nonContainer.length;
  // `dropped[k]`: the k-th non-container symbol is irrelevant and loses its body.
  const dropped = nonContainer.map(
    (sym) => !isAlwaysKeptSymbol(sym, hdrKeepEnd) && !(anyRelevant && sym.score >= RELEVANT_SCORE),
  );

  if (!anyRelevant) {
    // Nothing matched: keep short type definitions plus the first two and the last function.
    const typeKinds = ["struct", "enum", "type", "interface"];
    const fnKinds = ["fn", "function", "func", "def", "method"];
    let keptFnHead = 0;
    let lastFn = -1;
    for (let fi = 0; fi < ncLen; fi++) {
      const sym = nonContainer[fi];
      if (typeKinds.includes(sym.kindLabel) && symbolLineCount(sym) <= 25) {
        dropped[fi] = false;
      } else if (fnKinds.includes(sym.kindLabel)) {
        if (keptFnHead < 2) {
          dropped[fi] = false;
          keptFnHead++;
        }
        lastFn = fi;
      }
    }
    if (lastFn !== -1) dropped[lastFn] = false;
  }

  // Dropped symbols keep their signature (and closing brace line).
  for (let di = 0; di < ncLen; di++) {
    if (!dropped[di]) continue;
    const sym = nonContainer[di];
    const lastOmit = lang === SliceLang.Python ? sym.bodyEnd + 1 : sym.bodyEnd;
    for (let oi = Math.min(sym.sigEnd + 1, sym.decl + DROPPED_HEAD_LINES); oi < lastOmit; oi++) keep[oi] = 0;
  }
  // Leading wrapper lines precede the header window; trailing metadata follows the tail window.
  keep.fill(1, 0, hdrKeepEnd);
  keep.fill(1, tailKeepStart);

  const codeLine = (i) => trimAsciiSlice(buf.subarray(codeStarts[i], spans[i].contentEnd)).toString("utf8");
  const isTriviaGap = (from, to) => {
    for (let i = from; i < to; i++) {
      const tr = codeLine(i);
      if (tr && !isDocOrAttrLine(lang, tr)) return false;
    }
    return true;
  };

  // Collapse each run of adjacent dropped symbols, signatures included, into one omission.
  for (let ra = 0; ra < ncLen; ) {
    const first = nonContainer[ra];
    if (!dropped[ra] || first.sigStart < hdrKeepEnd || first.bodyEnd >= tailKeepStart) {
      ra++;
      continue;
    }
    let runLastLine = first.bodyEnd;
    let rb = ra + 1;
    while (rb < ncLen && dropped[rb]) {
      const nxt = nonContainer[rb];
      if (
        nxt.bodyEnd >= tailKeepStart ||
        nxt.containerName !== first.containerName ||
        !isTriviaGap(runLastLine + 1, nxt.sigStart)
      ) {
        break;
      }
      runLastLine = nxt.bodyEnd;
      rb++;
    }
    if (rb - ra >= MIN_COALESCED_SYMBOLS) {
      // Docs picked up mid block comment keep their `*` lines so the comment opened above stays closed.
      let from = first.sigStart;
      if (lang !== SliceLang.Python) {
        while (from < first.sigEnd && codeLine(from).startsWith("*")) from++;
      }
      keep.fill(0, from, runLastLine + 1);
    }
    ra = rb;
  }

  // Never omit tiny gaps (< 4 contiguous lines).
  for (let gi = firstCodeIdx; gi < codeEndIdx; ) {
    if (!keep[gi]) {
      let ge = gi;
      while (ge < codeEndIdx && !keep[ge]) ge++;
      if (ge - gi < 4) {
        for (let gf = gi; gf < ge; gf++) keep[gf] = 1;
      }
      gi = ge;
    } else {
      gi++;
    }
  }

  const commentPfx = lang === SliceLang.Python ? "#" : "//";
  const sepStr = lang === SliceLang.TsJs || lang === SliceLang.Python ? "." : "::";
  const parts = [];
  let keptCode = 0;
  let omittedCode = 0;
  let omissionMarkers = 0;
  let symCursor = 0;

  for (let ei = 0; ei < spans.length; ) {
    if (keep[ei]) {
      parts.push(buf.subarray(spans[ei].start, spans[ei].end));
      if (ei >= firstCodeIdx && ei < codeEndIdx) keptCode++;
      ei++;
    } else {
      let runEnd = ei;
      while (runEnd < spans.length && !keep[runEnd]) runEnd++;
      const lastIdx = runEnd - 1;
      omittedCode += runEnd - ei;
      omissionMarkers++;
      while (symCursor < ncLen && nonContainer[symCursor].bodyEnd < ei) symCursor++;
      // Every hidden definition is listed with its own lines, so one ranged read can fetch exactly it.
      const labels = [];
      let totalLabels = 0;
      let lastOwner = "";
      const whole = symCursor + 1 < ncLen && nonContainer[symCursor + 1].sigStart <= lastIdx;
      for (let scI = symCursor; scI < ncLen; scI++) {
        const sym = nonContainer[scI];
        if (sym.sigStart > lastIdx) break;
        if (sym.bodyEnd < ei) continue;
        totalLabels++;
        if (labels.length >= MAX_MARKER_LABELS) continue;
        // The kind and class are written once per stretch of siblings.
        const owner = `${sym.kindLabel} ${sym.containerName ? sym.containerName + sepStr : ""}`;
        const lbl = owner === lastOwner ? sym.name : owner + sym.name;
        lastOwner = owner;
        labels.push(whole ? `${lbl} ${lineNums[sym.sigStart]}-${lineNums[sym.bodyEnd]}` : lbl);
      }
      let marker = `${commentPfx} ... [lines ${lineNums[ei]}-${lineNums[lastIdx]} omitted by transfusion`;
      if (labels.length > 0) {
        marker += `: ${labels.join(", ")}`;
        if (totalLabels > labels.length) marker += `, +${totalLabels - labels.length} more`;
      }
      marker += "] ...\n";
      parts.push(Buffer.from(marker, "utf8"));
      ei = runEnd;
    }
  }
  const prevOut = Buffer.concat(parts);
  const footerPrefix = prevOut.length > 0 && prevOut[prevOut.length - 1] !== 10 ? "\n" : "";
  const footer = Buffer.from(
    `${footerPrefix}${commentPfx} [transfusion: kept ${keptCode}/${codeCount} lines. To see hidden code, read only its lines with offset and limit]`,
    "utf8",
  );
  const outBuf = Buffer.concat([prevOut, footer]);
  const compText = outBuf.toString("utf8");
  if (
    omittedCode >= 30 &&
    omissionMarkers * 4 <= omittedCode &&
    outBuf.length * 100 < buf.length * 80 &&
    !isWsOnlyStr(compText)
  ) {
    return { compText, passName: "slicer", passVer: PIPELINE_PASS_VER, changed: true };
  }
  return null;
}

// ---------------------------------------------------------------------------
// Pass 5 — Deterministic Tool-Schema Minifier
// ---------------------------------------------------------------------------

function isMarkdownHrLine(tr) {
  if (tr.length < 3) return false;
  const ch = tr[0];
  if (ch !== 45 && ch !== 42 && ch !== 95) return false;
  for (let i = 0; i < tr.length; i++) {
    if (tr[i] !== ch && tr[i] !== 32) return false;
  }
  return true;
}

/**
 * Replaces every closed `<example>...</example>` span with one space. Returns `text` unchanged when
 * there is no closed span or fewer than 24 bytes of substantive text would remain.
 */
function stripInlineExamples(text) {
  const lower = asciiLowerStr(text);
  let out = "";
  let pos = 0;
  for (;;) {
    const open = lower.indexOf("<example>", pos);
    if (open === -1) break;
    const close = lower.indexOf("</example>", open);
    if (close === -1) break;
    out += `${text.slice(pos, open)} `;
    pos = close + 10;
  }
  if (pos === 0) return text;
  out += text.slice(pos);
  return trimAsciiSlice(Buffer.from(out, "utf8")).length < 24 ? text : out;
}

function compactDescriptionText(raw, maxLen) {
  const source = Buffer.from(stripInlineExamples(raw), "utf8");
  const normLines = [];
  for (const sp of splitLineSpans(source)) {
    let tr = trimAsciiSlice(source.subarray(sp.start, sp.contentEnd));
    if (tr.length === 0 || isMarkdownHrLine(tr)) continue;
    let h = 0;
    while (h < tr.length && h < 6 && tr[h] === 35) h++;
    if (h > 0 && h < tr.length && tr[h] === 32) tr = tr.subarray(h + 1);
    normLines.push(tr.toString("utf8").replace(/[ \t]+/g, " "));
  }
  const norm = normLines.join("\n");
  if (!norm) return raw;
  const normBuf = Buffer.from(norm, "utf8");
  if (normBuf.length <= maxLen) return norm;

  // latin1 keeps one character per byte, so indices are byte offsets.
  const lower = asciiLowerStr(normBuf.toString("latin1"));
  let cut = normBuf.length;
  for (const pat of ["\nexamples:", "\nexample:", "<example>"]) {
    const idx = lower.indexOf(pat);
    if (idx >= 24 && idx < cut) cut = idx;
  }
  const workBuf = trimAsciiSlice(normBuf.subarray(0, cut));
  const work = workBuf.toString("utf8");
  if (workBuf.length <= maxLen && workBuf.length > 0) return work;

  const limit = maxLen > 3 ? maxLen - 3 : maxLen;
  if (limit >= workBuf.length) return work;
  const safeEnd = utf8FloorBoundary(workBuf, limit);
  let best = safeEnd;
  const backMin = Math.floor(safeEnd / 2);
  let foundSent = false;
  for (let s = safeEnd; s > backMin; s--) {
    if (workBuf[s - 1] === 10 || (workBuf[s - 1] === 46 && (s === workBuf.length || workBuf[s] === 32 || workBuf[s] === 10))) {
      best = s;
      foundSent = true;
      break;
    }
  }
  if (!foundSent) {
    for (let w = safeEnd; w > backMin; w--) {
      if (workBuf[w - 1] === 32 || workBuf[w - 1] === 9) {
        best = w - 1;
        break;
      }
    }
  }
  let ticks = 0;
  let lastTick = 0;
  for (let t = 0; t < best; t++) {
    if (workBuf[t] === 96) {
      ticks++;
      lastTick = t;
    }
  }
  if ((ticks & 1) === 1 && lastTick > 16) best = lastTick;
  const trimmed = trimAsciiSlice(workBuf.subarray(0, best));
  if (trimmed.length === 0) return workBuf.subarray(0, safeEnd).toString("utf8");
  return `${trimmed.toString("utf8")}...`;
}

const LITERAL_SUBTREE_KEYS = new Set(["const", "enum", "default", "examples", "cache_control"]);
const PROPERTIES_MAP_KEYS = new Set(["properties", "patternProperties", "$defs", "definitions"]);
const NESTED_SCHEMA_KEYS = new Set(["items", "additionalProperties", "not", "if", "then", "else"]);
const SCHEMA_ARRAY_KEYS = new Set(["anyOf", "oneOf", "allOf", "prefixItems"]);

/** Schema annotations with no validation semantics; only consulted for keys of a schema object. */
function isDroppableSchemaKey(k, val) {
  return k === "$comment" || k === "x-google-enum-descriptions" || k === "examples" || (k === "title" && val.isString);
}

/** Iterates object entries, rejecting duplicate keys. */
function* uniqueEntries(obj) {
  const seen = new Set();
  for (const entry of obj.value) {
    if (seen.has(entry[0])) throw new Error("duplicate key");
    seen.add(entry[0]);
    yield entry;
  }
}

/** Minified JSON text of `val`; numbers keep their exact source spelling. */
function minifyToolValue(val, depth, ctx, descCap) {
  if (depth > MAX_TOOLS_JSON_DEPTH) throw new Error("depth");
  if (val.isArray) {
    const elemCtx = ctx === "root" ? "tool" : ctx === "schema" ? "schema" : "literal";
    return `[${val.value.map((item) => minifyToolValue(item, depth + 1, elemCtx, 0)).join(",")}]`;
  }
  if (val.isObject) {
    const out = [];
    for (const [k, v] of uniqueEntries(val)) {
      if (ctx === "schema" && isDroppableSchemaKey(k, v)) {
        // Walk the dropped value with the same strictness (depth, duplicate keys).
        minifyToolValue(v, depth + 1, "literal", 0);
        continue;
      }
      let childCtx = "literal";
      let childDescCap = 0;
      if (ctx === "literal" || LITERAL_SUBTREE_KEYS.has(k)) {
        childCtx = "literal";
      } else if (ctx === "tool") {
        if (k === "function") childCtx = "toolFunc";
        else if (k === "input_schema" || k === "parameters") childCtx = "schema";
        else if (k === "description") childDescCap = TOOL_TOP_DESC_CAP;
      } else if (ctx === "toolFunc") {
        if (k === "parameters") childCtx = "schema";
        else if (k === "description") childDescCap = TOOL_TOP_DESC_CAP;
      } else if (ctx === "propsMap") {
        childCtx = "schema";
      } else if (ctx === "schema") {
        if (PROPERTIES_MAP_KEYS.has(k)) childCtx = "propsMap";
        else if (NESTED_SCHEMA_KEYS.has(k) || SCHEMA_ARRAY_KEYS.has(k)) childCtx = "schema";
        else if (k === "description") childDescCap = depth <= 2 ? TOOL_TOP_DESC_CAP : TOOL_PROP_DESC_CAP;
      }
      out.push(`${JSON.stringify(k)}:${minifyToolValue(v, depth + 1, childCtx, childDescCap)}`);
    }
    return `{${out.join(",")}}`;
  }
  if (val.isString) {
    return JSON.stringify(descCap > 0 ? compactDescriptionText(val.value, descCap) : val.value);
  }
  return val.raw;
}

/** `minify()`'s text when it is shorter than `val`'s wire bytes; null otherwise or on failure. */
function shrunkOrNull(val, minify) {
  try {
    const min = minify();
    return min !== null && Buffer.byteLength(min, "utf8") < Buffer.byteLength(val.raw, "utf8") ? min : null;
  } catch {
    return null;
  }
}

function minifyToolsWire(tools) {
  if (!tools.isArray) return null;
  return shrunkOrNull(tools, () => minifyToolValue(tools, 0, "root", 0));
}

/** One envelope level of a `tool_addition` block: 0 is the block itself, 1 its `tool` object. */
function minifyToolAdditionLevel(val, level) {
  const wantType = level === 0 ? "tool_addition" : "tool_definition";
  const childKey = level === 0 ? "tool" : "definition";
  if (!val.isObject) return null;
  let typeOk = false;
  let childOk = false;
  const out = [];
  for (const [k, v] of uniqueEntries(val)) {
    let text;
    if (k === "type") {
      if (!v.isString || v.value !== wantType) return null;
      text = JSON.stringify(v.value);
      typeOk = true;
    } else if (k === childKey) {
      if (!v.isObject) return null;
      // Depth 1 matches a `tools[]` element, so both paths apply identical caps.
      text = level === 0 ? minifyToolAdditionLevel(v, 1) : minifyToolValue(v, 1, "tool", 0);
      if (text === null) return null;
      childOk = true;
    } else {
      text = minifyToolValue(v, level + 1, "literal", 0);
    }
    out.push(`${JSON.stringify(k)}:${text}`);
  }
  return typeOk && childOk ? `{${out.join(",")}}` : null;
}

function minifyToolAdditionWire(block) {
  return shrunkOrNull(block, () => minifyToolAdditionLevel(block, 0));
}

/** Minifies a `tools[]` array with the `aggressive` rules; null when nothing shrinks. */
export function minifyToolsArray(tools) {
  const min = minifyToolsWire(asWire(tools));
  return min === null ? null : JSON.parse(min);
}

/**
 * Minifies the inline tool definition of one `tool_addition` content block with the `tools[]` rules.
 * Null for tool references, any other shape, or when nothing shrinks.
 */
export function minifyToolAddition(block) {
  const min = minifyToolAdditionWire(asWire(block));
  return min === null ? null : JSON.parse(min);
}

// ---------------------------------------------------------------------------
// Pipeline orchestrator
// ---------------------------------------------------------------------------

export function runCompressionPipeline(mode, inp, prevSnap, ctx) {
  const origBuf = Buffer.isBuffer(inp.content) ? inp.content : Buffer.from(inp.content || "", "utf8");
  const unchanged = () => ({
    compText: origBuf.toString("utf8"),
    passName: "unchanged",
    passVer: PIPELINE_PASS_VER,
    changed: false,
  });
  if (mode === "passthrough" || inp.hasExplicitRange || origBuf.length === 0) return unchanged();

  const accept = (out) => {
    if (!out || !out.changed || !out.compText) return null;
    const compLen = Buffer.byteLength(out.compText, "utf8");
    if (compLen === 0 || compLen >= origBuf.length || isWsOnlyStr(out.compText)) return null;
    return out;
  };

  let ranJunk = false;
  if (prevSnap) {
    if (prevSnap.contentHash && prevSnap.contentHash === inp.contentHash) {
      const same = accept(dedupFileReadOpt(inp, prevSnap));
      if (same) return same;
    } else {
      ranJunk = true;
      const jm = accept(guardJunkBlobOpt(inp));
      if (jm) return jm;
      const diff = accept(dedupFileReadOpt(inp, prevSnap));
      if (diff) return diff;
    }
  }
  if (!ranJunk) {
    const jo = accept(guardJunkBlobOpt(inp));
    if (jo) return jo;
  }
  const lo = accept(compactLogsOpt(inp));
  if (lo) return lo;
  if (mode === "balanced" || mode === "aggressive") {
    const so = accept(sliceCodeQueryAwareOpt(inp, ctx));
    if (so && (mode === "aggressive"
      || Buffer.byteLength(inp.content) - Buffer.byteLength(so.compText) >= (ctx?.minSliceSavings ?? BALANCED_MIN_SLICE_SAVINGS))) return so;
  }
  return unchanged();
}

// ---------------------------------------------------------------------------
// Canonical session fingerprinting (matches src/cache/fingerprint.blood)
// ---------------------------------------------------------------------------

function isVolatileBillingHeader(text) {
  return /^[ \t\r\n]*x-anthropic-billing-header:/.test(text);
}

function hashCanonicalJson(val, h, depth = 0) {
  if (depth > MAX_CANON_JSON_DEPTH) throw new Error("depth");
  if (val.isObject) {
    // Stable sort, so duplicate keys keep their source order.
    const fields = val.value
      .filter(([k]) => k !== "cache_control")
      .map(([k, v]) => [Buffer.from(k, "utf8"), v])
      .sort((a, b) => Buffer.compare(a[0], b[0]));
    updateFramed(h, "obj", u64LeBytes(fields.length));
    for (const [k, v] of fields) {
      updateFramed(h, "ok", k);
      hashCanonicalJson(v, h, depth + 1);
    }
  } else if (val.isArray) {
    updateFramed(h, "arr", u64LeBytes(val.value.length));
    for (const elem of val.value) hashCanonicalJson(elem, h, depth + 1);
  } else if (val.isString) {
    updateFramed(h, "str", val.value);
  } else if (val.kind === "number") {
    updateFramed(h, "num", val.raw);
  } else if (val.kind === "bool") {
    updateFramed(h, "bool", val.value ? "1" : "0");
  } else {
    updateFramed(h, "null", Buffer.alloc(0));
  }
}

function hashContentBlockObj(obj, h, textTag, blockTag, skipBilling) {
  let isTextType = false;
  let text = null;
  let hasOther = false;
  for (const [k, v] of obj.value) {
    if (k === "cache_control") continue;
    if (k === "type" && v.isString && (v.value === "text" || v.value === "input_text")) isTextType = true;
    else if (k === "text" && v.isString) text = v.value;
    else hasOther = true;
  }
  if (isTextType && text !== null && !hasOther) {
    if (skipBilling && isVolatileBillingHeader(text)) return false;
    updateFramed(h, textTag, text);
    return true;
  }
  updateFramed(h, blockTag, "start");
  hashCanonicalJson(obj, h, 0);
  updateFramed(h, blockTag, "end");
  return true;
}

/** Hashes a system (`isSystem`) or user content value; false when it held nothing to hash. */
function hashContent(val, h, isSystem) {
  const [textTag, blockTag] = isSystem ? ["sys_t", "sys_b"] : ["usr_t", "usr_b"];
  const hashElem = (el) => {
    if (el.isString) {
      if (isSystem && isVolatileBillingHeader(el.value)) return false;
      updateFramed(h, textTag, el.value);
      return true;
    }
    if (el.isObject) return hashContentBlockObj(el, h, textTag, blockTag, isSystem);
    hashCanonicalJson(el, h, 0);
    return true;
  };
  if (val.isString) return hashElem(val);
  if (val.isArray) {
    let any = false;
    for (const el of val.value) any = hashElem(el) || any;
    return any;
  }
  if (val.kind === "null") return false;
  hashCanonicalJson(val, h, 0);
  return true;
}

/** Top-level keys each route reads; every other key is forwarded without interpretation. */
const WIRE_ROUTE_KEYS = {
  "anthropic.messages": { system: "system", tools: ["tools"], messages: "messages" },
  "openai.chat_completions": { system: "", tools: ["tools", "functions"], messages: "messages" },
  "openai.responses": { system: "instructions", tools: ["tools"], messages: "input" },
};

/** True for a Responses tool call or tool output that is complete enough to be handled as one. */
function isResolvedToolItem(item) {
  const type = item.lastString("type");
  if (!item.lastString("call_id")) return false;
  return type === "function_call" || (type === "function_call_output" && item.all("output").length > 0);
}

function providerTagForRoute(route) {
  if (route === "anthropic.messages") return "anthropic";
  if (route === "openai.chat_completions") return "openai_chat";
  if (route === "openai.responses") return "openai_responses";
  return "";
}

export function computeSessionFingerprint(route, rawBody, clientSessionId = "") {
  const body = asWire(rawBody);
  const sysH = crypto.createHash("sha256");
  const toolsH = crypto.createHash("sha256");
  const userH = crypto.createHash("sha256");
  let hasSys = false;
  let hasTools = false;
  let hasUser = false;

  const feedSystem = (val) => {
    if (hashContent(val, sysH, true)) hasSys = true;
  };
  const feedUser = (val) => {
    if (!hasUser && hashContent(val, userH, false)) hasUser = true;
  };
  const feedMessage = (m) => {
    if (route === "openai.responses" && m.isString) feedUser(m);
    if (!m.isObject || hasUser) return;
    if (route === "openai.responses" && isResolvedToolItem(m)) return;
    const role = m.lastString("role");
    const [content] = m.all("content");
    if (content === undefined) return;
    if (role === "user") feedUser(content);
    else if (route !== "anthropic.messages" && (role === "system" || role === "developer")) feedSystem(content);
  };
  const keys = WIRE_ROUTE_KEYS[route] || { system: "", tools: [], messages: "" };
  for (const [key, val] of body.value) {
    if (key === keys.system) {
      feedSystem(val);
    } else if (keys.tools.includes(key) && val.isArray) {
      for (const t of val.value) {
        updateFramed(toolsH, "tool_start", "");
        hashCanonicalJson(t, toolsH, 0);
        updateFramed(toolsH, "tool_end", "");
        hasTools = true;
      }
    } else if (key === keys.messages) {
      if (val.isArray) val.value.forEach(feedMessage);
      else if (val.isString && route === "openai.responses") feedUser(val);
    }
  }

  const ptag = providerTagForRoute(route);
  if (!ptag || (!hasSys && !hasTools && !hasUser)) {
    return { sessionId: "", systemHash: "", toolsHash: "", firstUserHash: "", hasFirstUser: false, valid: false };
  }
  const sysHex = hasSys ? sysH.digest("hex") : "";
  const toolsHex = hasTools ? toolsH.digest("hex") : "";
  const userHex = hasUser ? userH.digest("hex") : "";
  const finalH = crypto.createHash("sha256");
  updateFramed(finalH, "domain", "transfusion:session:v1");
  updateFramed(finalH, "provider", ptag);
  if (clientSessionId) updateFramed(finalH, "client_session", clientSessionId);
  updateFramed(finalH, "system", sysHex);
  updateFramed(finalH, "tools", toolsHex);
  updateFramed(finalH, "first_user", userHex);
  return {
    sessionId: `sess_${finalH.digest("hex").slice(0, 24)}`,
    systemHash: sysHex,
    toolsHash: toolsHex,
    firstUserHash: userHex,
    hasFirstUser: hasUser,
    valid: true,
  };
}

// ---------------------------------------------------------------------------
// Prefix-stable session store
// ---------------------------------------------------------------------------

/**
 * Pinned block results and tools policies are never evicted: once a session has sent compressed
 * bytes, neither recomputing them nor falling back to the original keeps the prompt prefix stable.
 * Blood gets the same guarantee from its bounded LRU by reading evicted rows back from SQLite.
 * `capacity` therefore bounds only the `tool_addition` memo, whose values are pure recomputes.
 */
export class PrefixLru {
  constructor(capacity = DEFAULT_LRU_CAP) {
    this.capacity = capacity;
    this.map = new Map();
    this.toolAdditionMemo = new Map();
  }
  setToolAdditionMemo(key, val) {
    if (this.capacity <= 0) return;
    this.toolAdditionMemo.set(key, val);
  }
  get(key) {
    return this.map.get(key);
  }
  set(key, val) {
    this.map.set(key, val);
  }
  clear() {
    this.map.clear();
    this.toolAdditionMemo.clear();
  }
}

/** One request's view of a `PrefixLru`: writes stay staged until `publish`, which is all-or-nothing. */
class StagedWrites {
  constructor(lru) {
    this.lru = lru;
    this.entries = new Map();
    this.memos = new Map();
  }
  get(key) {
    return this.entries.get(key) ?? this.lru.get(key);
  }
  set(key, val) {
    this.entries.set(key, val);
  }
  getToolAdditionMemo(key) {
    return this.memos.get(key) ?? this.lru.toolAdditionMemo.get(key);
  }
  setToolAdditionMemo(key, val) {
    this.memos.set(key, val);
  }
  publish() {
    try {
      for (const [key, val] of this.entries) this.lru.set(key, val);
      for (const [key, val] of this.memos) this.lru.setToolAdditionMemo(key, val);
      // Evict only after all fallible writes succeed, preserving older memos on rollback.
      const memo = this.lru.toolAdditionMemo;
      while (memo.size > Math.max(0, this.lru.capacity)) memo.delete(memo.keys().next().value);
    } catch (err) {
      // Only misses are staged, so every staged key was absent before this request.
      for (const key of this.entries.keys()) this.lru.map.delete(key);
      for (const key of this.memos.keys()) this.lru.toolAdditionMemo.delete(key);
      throw err;
    }
  }
}

// ---------------------------------------------------------------------------
// Request scanner & prefix processor
// ---------------------------------------------------------------------------

const UNKNOWN_TOOL_META = Object.freeze({
  name: "",
  metaKnown: false,
  filePath: "",
  hasExplicitRange: false,
  hasSensitivePath: false,
  ambiguousPath: false,
});

/** Folds one tool input object into `meta`; anything else carries no path or range. */
function parseToolInputMeta(input, meta) {
  if (!input.isObject) return;
  for (const [k, v] of input.value) {
    if (PATH_KEYS.has(k)) {
      if (!v.isString) continue;
      if (isSensitiveFilePath(v.value)) meta.hasSensitivePath = true;
      if (v.value) {
        if (!meta.filePath) meta.filePath = v.value;
        else if (meta.filePath !== v.value) meta.ambiguousPath = true;
      }
    } else if (k === "command" || k === "cmd") {
      if (v.isString && isShellRangeCommand(v.value)) meta.hasExplicitRange = true;
    } else if (RANGE_KEYS.has(k) && v.kind !== "null") {
      meta.hasExplicitRange = true;
    }
  }
}

/** Parses a stringified `arguments` payload; throws on malformed objects so the request fails open. */
function parseToolArguments(text, meta) {
  // Only objects are walked, so any other payload just needs a recognizable first byte.
  const first = text.replace(/^[ \t\r\n]+/, "")[0];
  if (first === "{") parseToolInputMeta(parseWire(text, true), meta);
  else if (first === undefined || !'"[tfn-0123456789'.includes(first)) throw new SyntaxError("invalid arguments");
}

function makeScalarBlockKey(id, ranged) {
  return `s:${Buffer.byteLength(id, "utf8")}:${id}:${ranged ? "r1" : "r0"}`;
}

function makeArrayBlockKey(id, elemIdx, ranged) {
  return `a:${Buffer.byteLength(id, "utf8")}:${id}:${elemIdx}:${ranged ? "r1" : "r0"}`;
}

function makeCacheKey(sessionId, blockKey, contentHash) {
  return `${sessionId}|${blockKey}|${contentHash}`;
}

function pushCapped(arr, item, cap) {
  if (arr.length >= cap) arr.shift();
  arr.push(item);
}

/**
 * Genuine task text of a user text block: the text itself when it opens with no reminder, otherwise
 * what follows every leading `<system-reminder>` envelope. Null when nothing genuine is left.
 */
function genuineText(text) {
  const skipWs = (i) => {
    while (i < text.length && " \t\r\n".includes(text[i])) i++;
    return i;
  };
  let at = skipWs(0);
  let stripped = false;
  while (text.startsWith(REMINDER_OPEN, at)) {
    const close = text.indexOf(REMINDER_CLOSE, at + REMINDER_OPEN.length);
    if (close === -1) return null;
    at = skipWs(close + REMINDER_CLOSE.length);
    stripped = true;
  }
  if (at >= text.length) return null;
  return stripped ? text.slice(at) : text;
}

/** Byte-bounded accumulator for query-context text. */
class BoundedText {
  constructor(maxBytes) {
    this.maxBytes = maxBytes;
    this.parts = [];
    this.length = 0;
  }
  get full() {
    return this.length >= this.maxBytes;
  }
  /** Appends `text` on a new line, truncated to the remaining budget. */
  pushLine(text) {
    if (this.length > 0 && !this.full) {
      this.parts.push(Buffer.from("\n"));
      this.length++;
    }
    const b = Buffer.from(text, "utf8");
    const part = b.subarray(0, utf8FloorBoundary(b, Math.max(0, this.maxBytes - this.length)));
    this.parts.push(part);
    this.length += part.length;
  }
  toString() {
    return Buffer.concat(this.parts).toString("utf8");
  }
}

/** Appends the genuine text of one user content value in order, skipping reminders and non-text. */
function pushPromptParts(val, out) {
  if (val.isString) {
    const text = genuineText(val.value);
    if (text !== null) out.pushLine(text);
  } else if (val.isArray) {
    for (const el of val.value) {
      if (out.full) break;
      if (el.isString) {
        pushPromptParts(el, out);
      } else if (el.isObject) {
        for (const text of el.all("text")) if (text.isString && !out.full) pushPromptParts(text, out);
      }
    }
  }
}

/** Prompt of an OpenAI content array; a reminder-only turn falls back to the previous real prompt. */
function openaiArrayPrompt(body, content) {
  const own = new BoundedText(MAX_USER_PROMPT_BYTES);
  pushPromptParts(content, own);
  if (own.length > 0) return own.toString();
  let last = "";
  for (const [key, msgs] of body.value) {
    if ((key !== "messages" && key !== "input") || !msgs.isArray) continue;
    for (const msg of msgs.value) {
      const out = new BoundedText(MAX_USER_PROMPT_BYTES);
      if (msg.isString) pushPromptParts(msg, out);
      else if (msg.isObject && firstStringIs(msg, "role", "user")) {
        for (const c of msg.all("content")) pushPromptParts(c, out);
      }
      if (out.length > 0) last = out.toString();
    }
  }
  return last;
}

/** True when the first value stored under `key` is the string `want`. */
function firstStringIs(obj, key, want) {
  const [first] = obj.all(key);
  return first !== undefined && first.isString && first.value === want;
}

/** Appends every string value nested in `val`, one per line. */
function appendJsonStrings(val, out, depth = 0) {
  if (out.full || depth > 16) return;
  if (val.isString) {
    if (val.value) out.pushLine(val.value);
  } else if (val.isArray) {
    for (const v of val.value) appendJsonStrings(v, out, depth + 1);
  } else if (val.isObject) {
    for (const [, v] of val.value) appendJsonStrings(v, out, depth + 1);
  }
}

function extractCompressContext(body, latestUser, recentErrors, recentToolArgs) {
  const prompt = new BoundedText(MAX_USER_PROMPT_BYTES);
  for (const val of latestUser) {
    if (prompt.full) break;
    if (val.isArray) prompt.pushLine(openaiArrayPrompt(body, val));
    else pushPromptParts(val, prompt);
  }
  const joinStrings = (vals, maxBytes) =>
    vals
      .map((val) => {
        const out = new BoundedText(maxBytes);
        appendJsonStrings(val, out);
        return out.toString();
      })
      .join("\n");
  return {
    latestUserPrompt: prompt.toString(),
    recentErrorText: joinStrings(recentErrors, MAX_ERROR_TEXT_BYTES),
    recentToolArgs: joinStrings(recentToolArgs, MAX_TOOL_ARGS_BYTES),
  };
}

/** Minifies one `tool_addition` block, memoized per session; credential-bearing blocks stay verbatim. */
function resolveToolAddition(block, sessionId, store) {
  const raw = block.raw;
  const key = `${sessionId}|${sha256Hex(Buffer.from(raw, "utf8"))}`;
  const memo = store.getToolAdditionMemo(key);
  if (memo !== undefined) return { ...memo, known: true };
  let comp = containsCredentialPattern(raw) ? null : minifyToolAdditionWire(block);
  if (comp !== null && containsCredentialPattern(comp)) comp = null;
  const saved = comp === null ? 0 : Buffer.byteLength(raw, "utf8") - Buffer.byteLength(comp, "utf8");
  const entry = { comp, saved };
  store.setToolAdditionMemo(key, entry);
  return { ...entry, known: false };
}

function passBucketForName(name) {
  if (name === "logs") return "logs";
  if (name === "dedup_unchanged" || name === "dedup_diff") return "dedup";
  if (name === "junk") return "junk";
  if (name === "slicer") return "slicer";
  if (name === "tools") return "tools";
  return null;
}

/** Rewrites one request. Any failure, including in `lru`, forwards the original body and stores nothing. */
export function processRequest(route, rawBody, mode, lru, clientSessionId = "") {
  const origStr = typeof rawBody === "string" ? rawBody : JSON.stringify(rawBody);
  try {
    const store = new StagedWrites(lru);
    const result = rewriteRequest(route, origStr, mode, store, clientSessionId);
    store.publish();
    return result;
  } catch {
    return { ...untouchedResult(origStr), failOpen: true };
  }
}

function untouchedResult(origStr) {
  const origBytes = Buffer.byteLength(origStr, "utf8");
  return {
    origBytes,
    sentBytes: origBytes,
    newStrippedBytes: 0,
    replayedStrippedBytes: 0,
    passBytes: { logs: 0, dedup: 0, junk: 0, slicer: 0, tools: 0 },
    passes: [],
    failOpen: false,
    outStr: origStr,
  };
}

function rewriteRequest(route, origStr, mode, store, clientSessionId) {
  const result = untouchedResult(origStr);
  if (mode === "passthrough" || route === "passthrough" || result.origBytes === 0) {
    return result;
  }

  const isChat = route === "openai.chat_completions";
  const toolCalls = new Map();
  const targets = [];
  // Genuine content of the latest real user message: texts, or one OpenAI content array.
  let latestUser = [];
  // `at` is the message index that decides whether a block is new.
  const toolAdditions = [];
  let lastAssistantAt = -1;
  const recentErrors = [];
  const recentToolArgs = [];

  const registerTarget = (toolUseId, toolMeta, isError, isMultiPart, turnIndex, elemIdx, node) => {
    const contentBuf = Buffer.from(node.value, "utf8");
    targets.push({
      ...toolMeta,
      toolUseId,
      toolName: toolMeta.name,
      blockKey:
        elemIdx === null
          ? makeScalarBlockKey(toolUseId, toolMeta.hasExplicitRange)
          : makeArrayBlockKey(toolUseId, elemIdx, toolMeta.hasExplicitRange),
      isError,
      isMultiPart,
      turnIndex,
      contentBuf,
      contentHash: sha256Hex(contentBuf),
      node,
    });
  };

  /** Registers the text of one tool output: a string, or each text element of an array. */
  const registerToolOutput = (toolUseId, isError, turnIndex, content) => {
    const meta = toolCalls.get(toolUseId) || UNKNOWN_TOOL_META;
    if (content.isString) {
      registerTarget(toolUseId, meta, isError, false, turnIndex, null, content);
    } else if (content.isArray) {
      content.value.forEach((el, ei) => {
        if (!el.isObject) return;
        el.requireUnique("type", "text");
        const [text] = el.all("text");
        if (["text", "input_text", "output_text"].includes(el.lastString("type")) && text !== undefined && text.isString) {
          registerTarget(toolUseId, meta, isError, content.value.length !== 1, turnIndex, ei, text);
        }
      });
    }
  };

  const isGenuineUserContent = (content) => !content.isString || genuineText(content.value) !== null;

  const scanAnthropicMessage = (m, ti) => {
    m.requireUnique("role", "content");
    const role = m.lastString("role");
    if (role === "assistant") lastAssistantAt = ti;
    const [content] = m.all("content");
    if (content === undefined) return;
    if (!content.isArray) {
      if (role === "user" && isGenuineUserContent(content)) latestUser = [content];
      return;
    }
    const blocks = content.value.filter((blk) => blk.isObject);
    if (role === "system" || role === "developer") {
      for (const blk of blocks) if (firstStringIs(blk, "type", "tool_addition")) toolAdditions.push({ at: ti, node: blk });
    } else if (role === "assistant") {
      for (const blk of blocks) {
        blk.requireUnique("type");
        if (blk.lastString("type") !== "tool_use") continue;
        const input = blk.all("input").at(-1);
        if (input !== undefined) pushCapped(recentToolArgs, input, 4);
        const id = blk.lastString("id");
        if (!id) continue;
        const meta = { ...UNKNOWN_TOOL_META, name: blk.lastString("name"), metaKnown: true };
        if (input !== undefined) parseToolInputMeta(input, meta);
        toolCalls.set(id, meta);
      }
    } else if (role === "user") {
      const texts = [];
      for (const blk of blocks) {
        blk.requireUnique("type");
        const type = blk.lastString("type");
        if (type === "tool_addition") {
          toolAdditions.push({ at: ti, node: blk });
        } else if (type === "text" || type === "input_text") {
          const text = blk.all("text").filter((t) => t.isString && genuineText(t.value) !== null).at(-1);
          if (text !== undefined) texts.push(text);
        } else if (type === "tool_result") {
          blk.requireUnique("tool_use_id", "content");
          const id = blk.lastString("tool_use_id");
          const [output] = blk.all("content");
          if (!id || output === undefined) continue;
          const isError = blk.all("is_error").filter((v) => v.kind === "bool").at(-1)?.value === true;
          if (isError) pushCapped(recentErrors, output, 2);
          registerToolOutput(id, isError, ti, output);
        }
      }
      // One message can carry several genuine text blocks; only a later message replaces them.
      if (texts.length > 0) latestUser = texts;
    }
  };

  const scanChatMessage = (m, ti) => {
    m.requireUnique("role", "tool_call_id", "content");
    const role = m.lastString("role");
    const [content] = m.all("content");
    if (role === "assistant") {
      const calls = m.all("tool_calls").at(-1);
      if (calls === undefined || !calls.isArray) return;
      for (const tc of calls.value) {
        if (!tc.isObject) continue;
        const meta = { ...UNKNOWN_TOOL_META, metaKnown: true };
        for (const fn of tc.all("function")) {
          if (!fn.isObject) continue;
          meta.name = fn.all("name").filter((v) => v.isString).at(-1)?.value ?? meta.name;
          for (const args of fn.all("arguments")) {
            if (!args.isString) continue;
            pushCapped(recentToolArgs, args, 4);
            parseToolArguments(args.value, meta);
          }
        }
        const id = tc.lastString("id");
        if (id) toolCalls.set(id, meta);
      }
    } else if (role === "user") {
      if (content !== undefined && isGenuineUserContent(content)) latestUser = [content];
    } else if (role === "tool") {
      const id = m.lastString("tool_call_id");
      if (id && content !== undefined) registerToolOutput(id, false, ti, content);
    }
  };

  const scanResponsesItem = (item, ti) => {
    item.requireUnique("type", "role", "call_id", "output", "content");
    if (isResolvedToolItem(item)) {
      const callId = item.lastString("call_id");
      if (item.lastString("type") === "function_call") {
        const meta = { ...UNKNOWN_TOOL_META, name: item.lastString("name"), metaKnown: true };
        const args = item.all("arguments").filter((v) => v.isString).at(-1);
        if (args !== undefined) {
          pushCapped(recentToolArgs, args, 4);
          parseToolArguments(args.value, meta);
        }
        toolCalls.set(callId, meta);
      } else {
        registerToolOutput(callId, false, ti, item.all("output")[0]);
      }
      return;
    }
    const [content] = item.all("content");
    if (item.lastString("role") === "user" && content !== undefined && isGenuineUserContent(content)) {
      latestUser = [content];
    }
  };

  let body;
  let tools;
  let fp;
  try {
    body = parseWire(origStr);
    if (!body.isObject) throw new SyntaxError("not an object");
    const keys = WIRE_ROUTE_KEYS[route] || { system: "", tools: [], messages: "" };
    body.requireUnique(keys.system, keys.messages);
    // Chat Completions sends its schemas as `tools` or legacy `functions`; two of them are ambiguous.
    const toolValues = keys.tools.flatMap((key) => body.all(key));
    if (toolValues.length > 1) throw new SyntaxError("duplicate tools");
    [tools] = toolValues;

    const [messages] = body.all(keys.messages);
    if (messages !== undefined && messages.isArray) {
      // OpenAI groups consecutive tool outputs into a single one-based turn.
      let turn = 0;
      let previousTool = false;
      messages.value.forEach((m, mi) => {
        if (route === "anthropic.messages") {
          if (m.isObject) scanAnthropicMessage(m, mi);
          return;
        }
        const tool =
          m.isObject &&
          (isChat ? ["tool", "function"].includes(m.lastString("role")) : m.lastString("type") === "function_call_output");
        if (!tool || !previousTool) turn++;
        previousTool = tool;
        if (m.isObject) (isChat ? scanChatMessage : scanResponsesItem)(m, turn);
        else if (m.isString && !isChat && isGenuineUserContent(m)) latestUser = [m];
      });
    } else if (messages !== undefined && messages.isString && route === "openai.responses") {
      if (isGenuineUserContent(messages)) latestUser = [messages];
    }
    fp = computeSessionFingerprint(route, body, clientSessionId);
  } catch {
    result.failOpen = true;
    return result;
  }
  if (!fp.valid) return result;

  const ctx = extractCompressContext(body, latestUser, recentErrors, recentToolArgs);

  // Pin the Pass 5 policy per session so a mode change never alters bytes already sent.
  const hasTools = fp.toolsHash !== "";
  let minifyTools = false;
  let toolsPolicyInserted = false;
  if (hasTools || toolAdditions.length > 0) {
    const polKey = makeCacheKey(fp.sessionId, TOOLS_POLICY_KEY, hasTools ? fp.toolsHash : sha256Hex(Buffer.alloc(0)));
    let pol = store.get(polKey);
    if (pol === undefined) {
      const apply = mode === "aggressive";
      pol = { passName: apply ? "tools_agg_v2" : "tools_raw", unchanged: !apply };
      store.set(polKey, pol);
      toolsPolicyInserted = true;
    }
    minifyTools = pol.passName === "tools_agg_v2";
  }

  // Transcript-local snapshot tracking + `:b<hash8>` base-hash binding
  const candBaseByPath = new Map();
  // Latest read per path whose full text the agent can still see (never a sliced or summarized one).
  const transcriptBases = new Map();
  const seenPasses = new Set();
  const edits = [];
  const edit = (node, text) => edits.push({ start: node.start, end: node.end, text });
  const credit = (bucket, saved) => {
    result.newStrippedBytes += saved;
    if (bucket) {
      result.passBytes[bucket] += saved;
      seenPasses.add(bucket);
    }
  };

  for (let i = 0; i < targets.length; i++) {
    const t = targets[i];
    const isSens = t.hasSensitivePath || isSensitiveFilePath(t.filePath);
    const isByp = t.hasExplicitRange || t.ambiguousPath || isSens;
    if (isByp) continue;

    const snapElig =
      fp.hasFirstUser &&
      t.metaKnown &&
      isFileReadToolForSnapshot(t.toolName) &&
      Boolean(t.filePath) &&
      !t.isError &&
      !t.isMultiPart;

    let effKey = t.blockKey;
    let boundIdx;
    if (snapElig) {
      const pidx = candBaseByPath.get(t.filePath);
      if (pidx !== undefined) {
        const pt = targets[pidx];
        if (pt.turnIndex < t.turnIndex) {
          boundIdx = pidx;
          const btag = sha256Hex(`${pt.blockKey}:${pt.contentHash}`).slice(0, 8);
          effKey = `${t.blockKey}:b${btag}`;
        }
        if (pt.contentHash !== t.contentHash && pt.turnIndex < t.turnIndex) {
          candBaseByPath.set(t.filePath, i);
        }
      } else {
        candBaseByPath.set(t.filePath, i);
      }
    }

    const updateTranscriptBase = (passName) => {
      if (!snapElig || passName === "slicer" || passName === "junk" || passName === "dedup_unchanged") return;
      const prev = targets[transcriptBases.get(t.filePath)];
      if (prev === undefined || (prev.contentHash !== t.contentHash && prev.turnIndex < t.turnIndex)) {
        transcriptBases.set(t.filePath, i);
      }
    };

    const cacheKey = makeCacheKey(fp.sessionId, effKey, t.contentHash);
    const cached = store.get(cacheKey);
    if (cached !== undefined) {
      updateTranscriptBase(cached.passName);
      if (!cached.unchanged) {
        edit(t.node, JSON.stringify(cached.compText));
        result.replayedStrippedBytes += t.contentBuf.length - cached.compBytes;
      }
      continue;
    }
    if (containsCredentialPattern(t.contentBuf)) continue;

    let prevSnap = null;
    if (boundIdx !== undefined && transcriptBases.get(t.filePath) === boundIdx) {
      const pt = targets[boundIdx];
      prevSnap = { contentHash: pt.contentHash, turnSeen: pt.turnIndex, content: pt.contentBuf };
    }
    const outcome = runCompressionPipeline(
      mode,
      { ...t, content: t.contentBuf },
      prevSnap,
      { ...ctx, minSliceSavings: sliceFloor(result.origBytes - result.replayedStrippedBytes, body.model) },
    );
    if (outcome.changed && containsCredentialPattern(outcome.compText)) continue;
    updateTranscriptBase(outcome.passName);

    const compBytes = Buffer.byteLength(outcome.compText, "utf8");
    const unchanged = !outcome.changed || compBytes >= t.contentBuf.length || compBytes > MAX_PERSIST_BLOCK_BYTES;
    store.set(cacheKey, {
      passVer: PIPELINE_PASS_VER,
      origBytes: t.contentBuf.length,
      compBytes,
      compText: unchanged ? "" : outcome.compText,
      passName: outcome.passName,
      unchanged,
    });
    if (!unchanged) {
      edit(t.node, JSON.stringify(outcome.compText));
      credit(passBucketForName(outcome.passName), t.contentBuf.length - compBytes);
    }
  }

  // Pass 5 — tools[] minification under the pinned policy.
  if (minifyTools && hasTools) {
    const minTools = minifyToolsWire(tools);
    if (minTools !== null) {
      const saved = Buffer.byteLength(tools.raw, "utf8") - Buffer.byteLength(minTools, "utf8");
      edit(tools, minTools);
      if (toolsPolicyInserted) credit("tools", saved);
      else result.replayedStrippedBytes += saved;
    }
  }

  // Pass 5 on `tool_addition` blocks, under the same pinned policy.
  if (minifyTools) {
    for (const part of toolAdditions) {
      const min = resolveToolAddition(part.node, fp.sessionId, store);
      if (min.comp === null) continue;
      edit(part.node, min.comp);
      // Blocks appended after the last assistant output are credited once, then count as replayed.
      if (!min.known && (toolsPolicyInserted || part.at > lastAssistantAt)) credit("tools", min.saved);
      else result.replayedStrippedBytes += min.saved;
    }
  }

  if (edits.length === 0) return result;
  result.outStr = spliceEdits(origStr, edits);
  result.sentBytes = Buffer.byteLength(result.outStr, "utf8");
  result.passes = Array.from(seenPasses).sort();
  return result;
}

// ---------------------------------------------------------------------------
// Latency & RSS helpers
// ---------------------------------------------------------------------------

function readVmHwmKiB() {
  try {
    const txt = fs.readFileSync("/proc/self/status", "utf8");
    const m = txt.match(/^VmHWM:\s+(\d+)\s+kB/m);
    return m ? Number(m[1]) : 0;
  } catch {
    return 0;
  }
}

function percentile(sorted, p) {
  if (sorted.length === 0) return 0;
  const idx = Math.min(sorted.length - 1, Math.floor((sorted.length - 1) * p));
  return sorted[idx];
}

function summarizeSamples(samples) {
  if (samples.length === 0) return { count: 0, p50_us: 0, p95_us: 0, p99_us: 0, mean_us: 0.0 };
  const s = [...samples].sort((a, b) => a - b);
  const sum = s.reduce((a, b) => a + b, 0);
  return {
    count: s.length,
    p50_us: Math.round(percentile(s, 0.5)),
    p95_us: Math.round(percentile(s, 0.95)),
    p99_us: Math.round(percentile(s, 0.99)),
    mean_us: Number((sum / s.length).toFixed(2)),
  };
}

function parseArgs(argv) {
  const args = {
    corpus: "",
    mode: "safe",
    iters: 3,
    warmup: 1,
    out: "",
  };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--corpus" && i + 1 < argv.length) args.corpus = argv[++i];
    else if (a === "--mode" && i + 1 < argv.length) args.mode = argv[++i];
    else if (a === "--iters" && i + 1 < argv.length) args.iters = Number(argv[++i]);
    else if (a === "--warmup" && i + 1 < argv.length) args.warmup = Number(argv[++i]);
    else if (a === "--out" && i + 1 < argv.length) args.out = argv[++i];
  }
  return args;
}

export function runBenchmark(corpusPath, mode, iters, warmup) {
  const lines = fs.readFileSync(corpusPath, "utf8").split(/\r?\n/).filter((l) => l.trim().length > 0);
  const items = lines.map((line) => {
    const rec = JSON.parse(line);
    // The body's exact wire bytes, never a re-serialization.
    const bodyNode = parseWire(line).all("body").at(-1);
    const bodyStr = bodyNode.isString ? bodyNode.value : bodyNode.raw;
    return {
      id: rec.id,
      category: rec.category,
      route: rec.route,
      size_bucket: rec.size_bucket,
      session_id: rec.session_id || "",
      turn: rec.turn || 1,
      bodyStr,
    };
  });

  // Warmup
  for (let w = 0; w < warmup; w++) {
    const lru = new PrefixLru();
    for (const it of items) {
      processRequest(it.route, it.bodyStr, mode, lru, it.session_id);
    }
  }

  // Session replay benchmark
  const replayAll = [];
  const replayByBucket = {};
  const replayByCategory = {};
  let baselineHashes = null;
  let determinismMismatches = 0;
  let failOpenCount = 0;
  let savings = {
    orig_bytes: 0,
    sent_bytes: 0,
    new_stripped_bytes: 0,
    replayed_stripped_bytes: 0,
    pass_bytes: { logs: 0, dedup: 0, junk: 0, slicer: 0, tools: 0 },
  };
  let perPayload = [];

  for (let iter = 0; iter < iters; iter++) {
    const lru = new PrefixLru();
    const hashes = [];
    const iterPayload = [];
    let iterSavings = {
      orig_bytes: 0,
      sent_bytes: 0,
      new_stripped_bytes: 0,
      replayed_stripped_bytes: 0,
      pass_bytes: { logs: 0, dedup: 0, junk: 0, slicer: 0, tools: 0 },
    };
    for (const it of items) {
      const t0 = process.hrtime.bigint();
      const res = processRequest(it.route, it.bodyStr, mode, lru, it.session_id);
      const dtUs = Number(process.hrtime.bigint() - t0) / 1000;
      replayAll.push(dtUs);
      (replayByBucket[it.size_bucket] ||= []).push(dtUs);
      (replayByCategory[it.category] ||= []).push(dtUs);
      if (res.failOpen) failOpenCount++;
      const digest = sha256Hex(Buffer.from(res.outStr, "utf8"));
      hashes.push(digest);
      if (iter === 0) {
        iterSavings.orig_bytes += res.origBytes;
        iterSavings.sent_bytes += res.sentBytes;
        iterSavings.new_stripped_bytes += res.newStrippedBytes;
        iterSavings.replayed_stripped_bytes += res.replayedStrippedBytes;
        for (const k of ["logs", "dedup", "junk", "slicer", "tools"]) {
          iterSavings.pass_bytes[k] += res.passBytes[k];
        }
        iterPayload.push({
          id: it.id,
          category: it.category,
          size_bucket: it.size_bucket,
          orig_bytes: res.origBytes,
          sent_bytes: res.sentBytes,
          fail_open: res.failOpen,
          passes: res.passes,
          sha256: digest,
        });
      }
    }
    if (baselineHashes === null) {
      baselineHashes = hashes;
      savings = iterSavings;
      perPayload = iterPayload;
    } else {
      for (let i = 0; i < hashes.length; i++) {
        if (hashes[i] !== baselineHashes[i]) determinismMismatches++;
      }
    }
  }

  // Cold isolated benchmark (fresh LRU per payload)
  const coldAll = [];
  const coldByBucket = {};
  for (const it of items) {
    const lru = new PrefixLru();
    const t0 = process.hrtime.bigint();
    processRequest(it.route, it.bodyStr, mode, lru, it.session_id);
    const dtUs = Number(process.hrtime.bigint() - t0) / 1000;
    coldAll.push(dtUs);
    (coldByBucket[it.size_bucket] ||= []).push(dtUs);
  }

  const mapBuckets = (obj) => {
    const out = {};
    for (const k of Object.keys(obj).sort()) out[k] = summarizeSamples(obj[k]);
    return out;
  };
  const replaySummary = summarizeSamples(replayAll);
  const coldSummary = summarizeSamples(coldAll);
  const selfPath = fileURLToPath(import.meta.url);

  return {
    engine: "node",
    mode,
    corpus_count: items.length,
    warmup,
    iters,
    deterministic: determinismMismatches === 0,
    determinism_mismatches: determinismMismatches,
    fail_open_count: failOpenCount,
    peak_rss_kib: readVmHwmKiB(),
    binary_size_bytes: fs.statSync(selfPath).size,
    session_replay: {
      samples: replaySummary.count,
      p50_us: replaySummary.p50_us,
      p95_us: replaySummary.p95_us,
      p99_us: replaySummary.p99_us,
      mean_us: replaySummary.mean_us,
      max_us: replayAll.length ? Math.round(Math.max(...replayAll)) : 0,
      by_bucket: mapBuckets(replayByBucket),
      by_category: mapBuckets(replayByCategory),
    },
    cold_isolated: {
      samples: coldSummary.count,
      p50_us: coldSummary.p50_us,
      p95_us: coldSummary.p95_us,
      p99_us: coldSummary.p99_us,
      mean_us: coldSummary.mean_us,
      max_us: coldAll.length ? Math.round(Math.max(...coldAll)) : 0,
      by_bucket: mapBuckets(coldByBucket),
    },
    savings,
    per_payload: perPayload,
  };
}

function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.corpus) {
    process.stderr.write("usage: node transfusion_ref.mjs --corpus <path.jsonl> --mode <passthrough|safe|balanced|aggressive> --iters <N> --warmup <N> --out <json_path>\n");
    process.exit(2);
  }
  const report = runBenchmark(args.corpus, args.mode, args.iters, args.warmup);
  const json = JSON.stringify(report, null, 2);
  if (args.out) {
    fs.mkdirSync(path.dirname(path.resolve(args.out)), { recursive: true });
    fs.writeFileSync(args.out, json + "\n", "utf8");
  } else {
    process.stdout.write(json + "\n");
  }
}

const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) main();
