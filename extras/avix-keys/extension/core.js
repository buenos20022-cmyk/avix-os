// Хранилище и подписи. Формат файла .avix тот же, что в приложении для AVIX (core.py).
const enc = new TextEncoder(), dec = new TextDecoder();
const MAGIC = enc.encode('AVIXKEYS1\n');
const KDF = {n: 2 ** 17, r: 8, p: 1};
const EC = {name: 'ECDSA', namedCurve: 'P-256'};

export class BadPassword extends Error {}
export class BadFile extends Error {}
export class RequestError extends Error { constructor(name, message) { super(message); this.name = name; } }

export function b64e(buf) {
  let s = '';
  for (const b of new Uint8Array(buf)) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}
export const b64d = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
export function concat(...parts) {
  const a = parts.map(p => new Uint8Array(p)), out = new Uint8Array(a.reduce((n, p) => n + p.length, 0));
  let o = 0;
  for (const p of a) { out.set(p, o); o += p.length; }
  return out;
}
const sha256 = async d => new Uint8Array(await crypto.subtle.digest('SHA-256', d));
const rnd = n => crypto.getRandomValues(new Uint8Array(n));

// ---------- scrypt (RFC 7914) ----------
async function pbkdf2(pw, salt, bytes) {
  const k = await crypto.subtle.importKey('raw', pw, 'PBKDF2', false, ['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({name: 'PBKDF2', hash: 'SHA-256', salt, iterations: 1}, k, bytes * 8));
}
function blockMix(B, Y, r) {
  const x = new Uint32Array(16), n = 2 * r;
  x.set(B.subarray((n - 1) * 16, n * 16));
  for (let i = 0; i < n; i++) {
    for (let j = 0; j < 16; j++) x[j] ^= B[i * 16 + j];
    let a0 = x[0], a1 = x[1], a2 = x[2], a3 = x[3], a4 = x[4], a5 = x[5], a6 = x[6], a7 = x[7],
      a8 = x[8], a9 = x[9], b0 = x[10], b1 = x[11], b2 = x[12], b3 = x[13], b4 = x[14], b5 = x[15], t;
    for (let k = 0; k < 8; k += 2) {
      t = a0 + b2 | 0; a4 ^= t << 7 | t >>> 25; t = a4 + a0 | 0; a8 ^= t << 9 | t >>> 23; t = a8 + a4 | 0; b2 ^= t << 13 | t >>> 19; t = b2 + a8 | 0; a0 ^= t << 18 | t >>> 14;
      t = a5 + a1 | 0; a9 ^= t << 7 | t >>> 25; t = a9 + a5 | 0; b3 ^= t << 9 | t >>> 23; t = b3 + a9 | 0; a1 ^= t << 13 | t >>> 19; t = a1 + b3 | 0; a5 ^= t << 18 | t >>> 14;
      t = b0 + a6 | 0; b4 ^= t << 7 | t >>> 25; t = b4 + b0 | 0; a2 ^= t << 9 | t >>> 23; t = a2 + b4 | 0; a6 ^= t << 13 | t >>> 19; t = a6 + a2 | 0; b0 ^= t << 18 | t >>> 14;
      t = b5 + b1 | 0; a3 ^= t << 7 | t >>> 25; t = a3 + b5 | 0; a7 ^= t << 9 | t >>> 23; t = a7 + a3 | 0; b1 ^= t << 13 | t >>> 19; t = b1 + a7 | 0; b5 ^= t << 18 | t >>> 14;
      t = a0 + a3 | 0; a1 ^= t << 7 | t >>> 25; t = a1 + a0 | 0; a2 ^= t << 9 | t >>> 23; t = a2 + a1 | 0; a3 ^= t << 13 | t >>> 19; t = a3 + a2 | 0; a0 ^= t << 18 | t >>> 14;
      t = a5 + a4 | 0; a6 ^= t << 7 | t >>> 25; t = a6 + a5 | 0; a7 ^= t << 9 | t >>> 23; t = a7 + a6 | 0; a4 ^= t << 13 | t >>> 19; t = a4 + a7 | 0; a5 ^= t << 18 | t >>> 14;
      t = b0 + a9 | 0; b1 ^= t << 7 | t >>> 25; t = b1 + b0 | 0; a8 ^= t << 9 | t >>> 23; t = a8 + b1 | 0; a9 ^= t << 13 | t >>> 19; t = a9 + a8 | 0; b0 ^= t << 18 | t >>> 14;
      t = b5 + b4 | 0; b2 ^= t << 7 | t >>> 25; t = b2 + b5 | 0; b3 ^= t << 9 | t >>> 23; t = b3 + b2 | 0; b4 ^= t << 13 | t >>> 19; t = b4 + b3 | 0; b5 ^= t << 18 | t >>> 14;
    }
    x[0] += a0; x[1] += a1; x[2] += a2; x[3] += a3; x[4] += a4; x[5] += a5; x[6] += a6; x[7] += a7;
    x[8] += a8; x[9] += a9; x[10] += b0; x[11] += b1; x[12] += b2; x[13] += b3; x[14] += b4; x[15] += b5;
    Y.set(x, ((i & 1) * r + (i >> 1)) * 16);
  }
}
export async function scrypt(password, salt, {n, r, p} = KDF) {
  const pw = enc.encode(password), words = 32 * r;
  const B = await pbkdf2(pw, salt, 128 * r * p);
  const V = new Uint32Array(n * words);
  for (let k = 0; k < p; k++) {
    let X = new Uint32Array(B.buffer.slice(k * 128 * r, (k + 1) * 128 * r)), Y = new Uint32Array(words);
    for (let i = 0; i < n; i++) { V.set(X, i * words); blockMix(X, Y, r); [X, Y] = [Y, X]; }
    for (let i = 0; i < n; i++) {
      const o = (X[words - 16] & (n - 1)) * words;
      for (let j = 0; j < words; j++) X[j] ^= V[o + j];
      blockMix(X, Y, r); [X, Y] = [Y, X];
    }
    B.set(new Uint8Array(X.buffer), k * 128 * r);
  }
  return pbkdf2(pw, B, 32);
}

// ---------- зашифрованный файл ----------
export async function seal(keys, key, salt) {
  const nonce = rnd(12), head = enc.encode(JSON.stringify({kdf: KDF, salt: b64e(salt), nonce: b64e(nonce)}));
  const k = await crypto.subtle.importKey('raw', key, 'AES-GCM', false, ['encrypt']);
  const body = await crypto.subtle.encrypt({name: 'AES-GCM', iv: nonce, additionalData: concat(MAGIC, head)}, k, enc.encode(JSON.stringify({keys})));
  return concat(MAGIC, head, [10], body);
}
function parse(raw) {
  try {
    if (!MAGIC.every((b, i) => raw[i] === b)) throw 0;
    const rest = raw.subarray(MAGIC.length), nl = rest.indexOf(10), head = rest.subarray(0, nl), h = JSON.parse(dec.decode(head));
    const salt = b64d(h.salt), nonce = b64d(h.nonce);
    if (nl < 0 || h.kdf.n !== KDF.n || h.kdf.r !== KDF.r || h.kdf.p !== KDF.p || salt.length !== 16 || nonce.length !== 12) throw 0;
    return {head, salt, nonce, body: rest.subarray(nl + 1)};
  } catch { throw new BadFile('Это не файл «Ключи AVIX» или он повреждён'); }
}
export async function openWithKey(raw, key) {
  const f = parse(raw), k = await crypto.subtle.importKey('raw', key, 'AES-GCM', false, ['decrypt']);
  let plain;
  try {
    plain = await crypto.subtle.decrypt({name: 'AES-GCM', iv: f.nonce, additionalData: concat(MAGIC, f.head)}, k, f.body);
  } catch { throw new BadPassword('Пароль не подошёл'); }
  return JSON.parse(dec.decode(plain)).keys;
}
export async function openFile(raw, password) {
  const {salt} = parse(raw), key = await scrypt(password, salt);
  return {keys: await openWithKey(raw, key), key, salt};
}

// Файл лежит в storage.local (зашифрован), ключ от него — в storage.session (только память).
export const vault = {
  async raw() { const {vault: v} = await chrome.storage.local.get('vault'); return v ? b64d(v) : null; },
  async session() { const {open} = await chrome.storage.session.get('open'); return open ? {key: b64d(open.key), salt: b64d(open.salt)} : null; },
  async keys() { const s = await this.session(), raw = await this.raw(); return s && raw ? openWithKey(raw, s.key) : null; },
  async remember(key, salt) { await chrome.storage.session.set({open: {key: b64e(key), salt: b64e(salt)}}); await this.touch(); },
  async touch() { await chrome.alarms.create('lock', {delayInMinutes: 30}); },
  async lock() { await chrome.storage.session.remove('open'); },
  async write(keys, key, salt) {
    const raw = await seal(keys, key, salt);
    await chrome.storage.local.set({vault: b64e(raw)});
    return raw;
  },
  async create(password, keys = []) {
    if (await this.raw()) throw new Error('Хранилище уже есть');
    const salt = rnd(16), key = await scrypt(password, salt);
    await this.write(keys, key, salt); await this.remember(key, salt);
  },
  async unlock(password) { const f = await openFile(await this.raw(), password); await this.remember(f.key, f.salt); },
  async check(password) { try { await openFile(await this.raw(), password); return true; } catch { return false; } },
  async changePassword(password) {
    const salt = rnd(16), key = await scrypt(password, salt);
    await navigator.locks.request('avix-vault', async () => {
      await this.write(await this.keys(), key, salt); await this.remember(key, salt);
    });
    await chrome.storage.local.set({needBackup: true});
  },
  // Все изменения по одному: два окна не затрут друг друга.
  async change(fn, important = true) {
    return navigator.locks.request('avix-vault', async () => {
      const s = await this.session(), keys = await this.keys();
      if (!keys) throw new Error('Хранилище заблокировано');
      await this.write(fn(keys), s.key, s.salt);
      if (important) await chrome.storage.local.set({needBackup: true});
    });
  },
  async backup() {
    const s = await this.session(), keys = await this.keys(), raw = await seal(keys, s.key, s.salt);
    if (JSON.stringify(await openWithKey(raw, s.key)) !== JSON.stringify(keys)) throw new Error('Копия не совпала с оригиналом');
    return {raw, count: keys.length};
  },
};

// ---------- WebAuthn ----------
const FLAGS = 0x01 | 0x04 | 0x08 | 0x10; // UP UV BE BS
export const clientOf = o => o.extensions.remoteDesktopClientOverride; // адрес сообщает сам Chrome
export const rpOf = (kind, o) => (kind === 'create' ? o.rp?.id : o.rpId) || new URL(clientOf(o).origin).hostname;
const strip = s => s.replace(/=+$/, '');
function clientData(type, o) {
  const c = clientOf(o);
  return enc.encode(JSON.stringify({type, challenge: strip(o.challenge), origin: c.origin, crossOrigin: !c.sameOriginWithAncestors}));
}
const authData = async (rp, flags, extra = []) => concat(await sha256(enc.encode(rp)), [flags, 0, 0, 0, 0], extra);

export function forSite(keys, rp, allowed) {
  const ids = new Set((allowed || []).map(c => strip(c.id)));
  return keys.filter(k => k.rp === rp && (!ids.size || ids.has(k.id)));
}
export function precheckCreate(o, keys) {
  if (!(o.pubKeyCredParams || []).some(p => p.alg === -7)) throw new RequestError('NotSupportedError', 'ES256 required');
  const ex = o.excludeCredentials || [];
  if (ex.length && forSite(keys, rpOf('create', o), ex).length) throw new RequestError('InvalidStateError', 'Credential already registered');
}
export async function makeCredential(o) {
  const rp = rpOf('create', o), pair = await crypto.subtle.generateKey(EC, true, ['sign', 'verify']);
  const [raw, spki, pkcs8] = await Promise.all([['raw', pair.publicKey], ['spki', pair.publicKey], ['pkcs8', pair.privateKey]].map(a => crypto.subtle.exportKey(...a)));
  const pt = new Uint8Array(raw), cid = rnd(32);
  const cose = concat([0xa5, 1, 2, 3, 0x26, 0x20, 1, 0x21, 0x58, 32], pt.slice(1, 33), [0x22, 0x58, 32], pt.slice(33));
  const auth = await authData(rp, FLAGS | 0x40, concat(new Uint8Array(16), [0, 32], cid, cose));
  const str = s => concat([0x60 | s.length], enc.encode(s));
  const att = concat([0xa3], str('fmt'), str('none'), str('attStmt'), [0xa0], str('authData'), [0x58, auth.length], auth);
  const id = b64e(cid);
  const entry = {id, rp, rp_name: o.rp?.name || rp, user_id: strip(o.user.id), user: o.user.name || '', display: o.user.displayName || '',
    created: Math.floor(Date.now() / 1000), used: null, key: b64e(pkcs8)};
  const response = {id, rawId: id, type: 'public-key', authenticatorAttachment: 'platform',
    clientExtensionResults: o.extensions.credProps ? {credProps: {rk: true}} : {},
    response: {clientDataJSON: b64e(clientData('webauthn.create', o)), attestationObject: b64e(att), authenticatorData: b64e(auth),
      transports: ['internal'], publicKeyAlgorithm: -7, publicKey: b64e(spki)}};
  return {entry, response};
}
function derSig(raw) {
  const int = b => { let i = 0; while (i < 31 && !b[i]) i++; b = b.slice(i); if (b[0] & 0x80) b = concat([0], b); return concat([2, b.length], b); };
  const body = concat(int(raw.slice(0, 32)), int(raw.slice(32)));
  return concat([0x30, body.length], body);
}
export async function getAssertion(entry, o) {
  const rp = rpOf('get', o);
  if (entry.rp !== rp) throw new RequestError('NotAllowedError', 'Wrong site');
  const client = clientData('webauthn.get', o), auth = await authData(rp, FLAGS);
  const k = await crypto.subtle.importKey('pkcs8', b64d(entry.key), EC, false, ['sign']);
  const sig = new Uint8Array(await crypto.subtle.sign({name: 'ECDSA', hash: 'SHA-256'}, k, concat(auth, await sha256(client))));
  return {id: entry.id, rawId: entry.id, type: 'public-key', authenticatorAttachment: 'platform', clientExtensionResults: {},
    response: {clientDataJSON: b64e(client), authenticatorData: b64e(auth), signature: b64e(derSig(sig)), userHandle: entry.user_id}};
}
