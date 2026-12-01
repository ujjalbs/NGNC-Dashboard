import fs from 'node:fs';
import crypto from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import express from 'express';
import QRCode from 'qrcode';
import pino from 'pino';
import makeWASocket, {
  useMultiFileAuthState,
  fetchLatestBaileysVersion,
  fetchLatestWaWebVersion,
  makeCacheableSignalKeyStore,
  DisconnectReason,
  getContentType,
  jidNormalizedUser,
} from '@whiskeysockets/baileys';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = Number(process.env.NGNC_WA_PORT || 3050);
const FLASK_URL = (process.env.NGNC_FLASK_URL || 'http://127.0.0.1:5050').replace(/\/+$/, '');
const AUTH_DIR = path.resolve(__dirname, 'auth_state');
const LID_MAP_FILE = path.resolve(__dirname, 'lid_map.json');

function resolveBridgeSecret() {
  if (process.env.NGNC_WA_SECRET) return process.env.NGNC_WA_SECRET.trim();
  const secFile = path.resolve(__dirname, '..', '.ngnc_secret');
  try {
    if (fs.existsSync(secFile)) {
      const raw = fs.readFileSync(secFile, 'utf8').trim();
      if (raw) {
        return crypto.createHash('sha256').update(`${raw}:wa-bridge`).digest('hex').slice(0, 32);
      }
    }
  } catch (_) {}
  return 'ngnc-wa-local-bridge';
}
const BRIDGE_SECRET = resolveBridgeSecret();

fs.mkdirSync(AUTH_DIR, { recursive: true });

const log = pino({ level: process.env.WA_LOG_LEVEL || 'warn' });

let sock = null;
let reconnectTimer = null;
let connectGeneration = 0;

const state = {
  status: 'disconnected', // disconnected | connecting | connected | logged_out | error
  phone: null,
  pushName: null,
  qrAvailable: false,
  lastQrDataUrl: null,
  lastQrAt: null,
  connectedAt: null,
  lastError: null,
  reconnectAttempts: 0,
};

const lidMap = new Map();
const groupTitles = new Map();
let liveGroupsCache = { at: 0, data: null };
const pendingIngestQueue = [];
let flushTimer = null;

try {
  if (fs.existsSync(LID_MAP_FILE)) {
    const parsed = JSON.parse(fs.readFileSync(LID_MAP_FILE, 'utf8'));
    for (const [k, v] of Object.entries(parsed || {})) {
      lidMap.set(k, v);
    }
  }
} catch (_) {}

function saveLidMap() {
  try {
    const obj = Object.fromEntries(lidMap.entries());
    fs.writeFileSync(LID_MAP_FILE, JSON.stringify(obj), 'utf8');
  } catch (_) {}
}

function normJid(jid) {
  if (!jid) return '';
  try {
    return jidNormalizedUser(jid) || jid;
  } catch (_) {
    return jid;
  }
}

function digitsOnly(s) {
  return String(s || '').replace(/\D+/g, '');
}

function learnLid(msg) {
  const key = msg?.key || {};
  const part = normJid(key.participant || '');
  const alt = normJid(key.participantAlt || key.senderPn || '');
  if (part.endsWith('@lid') && alt && !alt.endsWith('@lid')) {
    const pn = digitsOnly(alt.split('@')[0]);
    if (pn) {
      lidMap.set(part, pn);
      saveLidMap();
    }
  }
}

function resolveSender(msg, isGroup) {
  const key = msg?.key || {};
  if (msg?.key?.fromMe) {
    return {
      senderJid: state.phone ? `${state.phone}@s.whatsapp.net` : 'self',
      senderPhone: state.phone || '',
      senderName: state.pushName || 'You',
    };
  }
  const rawJid = normJid(isGroup ? (key.participant || '') : (key.remoteJid || ''));
  let phone = '';
  if (rawJid.endsWith('@lid')) {
    const alt = normJid(key.participantAlt || key.senderPn || '');
    if (alt && !alt.endsWith('@lid')) {
      phone = digitsOnly(alt.split('@')[0]);
      if (phone) {
        lidMap.set(rawJid, phone);
        saveLidMap();
      }
    } else if (lidMap.has(rawJid)) {
      phone = lidMap.get(rawJid);
    }
  } else if (rawJid) {
    phone = digitsOnly(rawJid.split('@')[0]);
  }
  const pushName = msg?.pushName || msg?.verifiedBizName || phone || rawJid.split('@')[0] || 'Unknown';
  return {
    senderJid: rawJid,
    senderPhone: phone,
    senderName: pushName,
  };
}

function extractBody(msg) {
  const m = msg?.message || {};
  if (!m || typeof m !== 'object') return '';
  if (m.ephemeralMessage?.message) return extractBody({ message: m.ephemeralMessage.message });
  if (m.viewOnceMessage?.message) return extractBody({ message: m.viewOnceMessage.message });
  if (m.viewOnceMessageV2?.message) return extractBody({ message: m.viewOnceMessageV2.message });
  return (
    m.conversation ||
    m.extendedTextMessage?.text ||
    m.imageMessage?.caption ||
    m.videoMessage?.caption ||
    m.documentMessage?.caption ||
    m.documentWithCaptionMessage?.message?.documentMessage?.caption ||
    m.buttonsResponseMessage?.selectedDisplayText ||
    m.listResponseMessage?.title ||
    ''
  );
}

function isPlumbing(msg) {
  const m = msg?.message;
  if (!m) return true;
  const type = getContentType(m);
  if (!type) return true;
  if (type === 'protocolMessage' || type === 'senderKeyDistributionMessage') return true;
  return false;
}

function toMsgTimestamp(rawTs) {
  if (!rawTs) return Math.floor(Date.now() / 1000);
  if (typeof rawTs === 'number') return rawTs;
  if (typeof rawTs === 'object' && typeof rawTs.low === 'number') return rawTs.low;
  const n = Number(rawTs);
  return Number.isFinite(n) && n > 0 ? n : Math.floor(Date.now() / 1000);
}

async function resolveGroupTitle(jid) {
  if (!jid.endsWith('@g.us')) return jid.split('@')[0];
  if (groupTitles.has(jid)) return groupTitles.get(jid);
  if (sock && state.status === 'connected') {
    try {
      const meta = await sock.groupMetadata(jid);
      if (meta?.subject) {
        groupTitles.set(jid, meta.subject);
        return meta.subject;
      }
    } catch (_) {}
  }
  return jid;
}

function enqueueIngest(item) {
  pendingIngestQueue.push(item);
  if (!flushTimer) {
    flushTimer = setTimeout(flushIngestQueue, 400);
  }
}

async function flushIngestQueue() {
  flushTimer = null;
  if (!pendingIngestQueue.length) return;
  const batch = pendingIngestQueue.splice(0, 60);
  try {
    const resp = await fetch(`${FLASK_URL}/api/whatsapp/internal/ingest`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-WA-Bridge-Secret': BRIDGE_SECRET,
      },
      body: JSON.stringify({ messages: batch }),
    });
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status}`);
    }
  } catch (err) {
    // Re-queue bounded batch if Flask is restarting
    if (pendingIngestQueue.length < 600) {
      pendingIngestQueue.unshift(...batch);
    }
    flushTimer = setTimeout(flushIngestQueue, 3000);
    log.warn({ err: err.message }, 'flushIngestQueue retry scheduled');
  }
  if (pendingIngestQueue.length && !flushTimer) {
    flushTimer = setTimeout(flushIngestQueue, 250);
  }
}

async function ingestWaMessage(msg) {
  try {
    if (!msg?.key?.remoteJid) return;
    const chatJid = normJid(msg.key.remoteJid);
    if (!chatJid || chatJid === 'status@broadcast') return;

    const isUndecryptable = !msg.message && msg.messageStubType === 2;
    if (!isUndecryptable && isPlumbing(msg)) return;

    learnLid(msg);
    const isGroup = chatJid.endsWith('@g.us');
    const fromMe = !!msg.key.fromMe;
    const { senderJid, senderPhone, senderName } = resolveSender(msg, isGroup);
    const msgType = isUndecryptable
      ? 'undecryptable'
      : (getContentType(msg.message || {}) || 'text').replace(/Message$/, '');
    let body = isUndecryptable ? '[Message could not be decrypted]' : extractBody(msg);
    if (!body && msgType !== 'text' && !isUndecryptable) {
      body = `[${msgType} attachment]`;
    }
    if (!body && !isUndecryptable) return;

    const chatTitle = isGroup ? await resolveGroupTitle(chatJid) : (senderName || chatJid.split('@')[0]);
    const ts = toMsgTimestamp(msg.messageTimestamp);

    enqueueIngest({
      wa_message_id: msg.key.id || `${chatJid}_${ts}_${Math.random().toString(36).slice(2, 8)}`,
      chat_jid: chatJid,
      chat_title: chatTitle,
      is_group: isGroup,
      sender_jid: senderJid,
      sender_phone: senderPhone,
      sender_name: isGroup ? senderName : (fromMe ? (state.pushName || 'You') : senderName),
      direction: fromMe ? 'out' : 'in',
      msg_type: msgType,
      body,
      msg_timestamp: ts,
    });
  } catch (err) {
    log.warn({ err: err.message }, 'ingestWaMessage error');
  }
}

async function refreshGroupDirectory() {
  if (!sock || state.status !== 'connected') {
    throw new Error('WhatsApp session is not connected');
  }
  const age = Date.now() - liveGroupsCache.at;
  if (liveGroupsCache.data && age < 60_000) {
    return liveGroupsCache.data;
  }
  const raw = await sock.groupFetchAllParticipating();
  const list = Object.values(raw || {}).map((g) => {
    const jid = normJid(g.id);
    const title = g.subject || jid;
    groupTitles.set(jid, title);
    return {
      jid,
      title,
      participants_count: Array.isArray(g.participants) ? g.participants.length : 0,
    };
  });
  liveGroupsCache = { at: Date.now(), data: list };
  return list;
}

function clearReconnect() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
}

function scheduleReconnect() {
  clearReconnect();
  const delay = Math.min(60_000, 10_000 + state.reconnectAttempts * 5_000);
  state.reconnectAttempts += 1;
  reconnectTimer = setTimeout(() => {
    connectWhatsApp().catch((e) => {
      state.lastError = e.message;
    });
  }, delay);
}

async function resolveWaVersion() {
  if (/^\d+\.\d+\.\d+$/.test(process.env.WA_VERSION || '')) {
    return process.env.WA_VERSION.split('.').map(Number);
  }
  try {
    if (typeof fetchLatestWaWebVersion === 'function') {
      const web = await fetchLatestWaWebVersion();
      if (web?.isLatest && Array.isArray(web.version)) {
        return web.version;
      }
    }
  } catch (err) {
    log.warn({ err: err.message }, 'fetchLatestWaWebVersion failed; falling back');
  }
  try {
    const gh = await fetchLatestBaileysVersion();
    if (Array.isArray(gh?.version)) return gh.version;
  } catch (_) {}
  return [2, 3000, 1056685290];
}

async function connectWhatsApp() {
  clearReconnect();
  const gen = ++connectGeneration;
  if (sock) {
    try {
      sock.ev.removeAllListeners();
      sock.end?.(new Error('Reconnecting'));
    } catch (_) {}
    sock = null;
  }

  state.status = 'connecting';
  state.lastError = null;

  const { state: authState, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const version = await resolveWaVersion();
  console.log(`[WA-Bridge] Connecting with WA Web version ${version.join('.')}`);

  if (gen !== connectGeneration) return;

  sock = makeWASocket({
    version,
    logger: log,
    printQRInTerminal: false,
    auth: {
      creds: authState.creds,
      keys: makeCacheableSignalKeyStore(authState.keys, log),
    },
    browser: ['NGNC-Dashboard', 'Chrome', '128.0.0'],
    markOnlineOnConnect: false,
    syncFullHistory: false,
    generateHighQualityLinkPreview: false,
    connectTimeoutMs: 60_000,
    defaultQueryTimeoutMs: 120_000,
    keepAliveIntervalMs: 25_000,
    retryRequestDelayMs: 1_000,
  });

  sock.ev.on('creds.update', saveCreds);

  sock.ev.on('connection.update', async (update) => {
    if (gen !== connectGeneration) return;
    const { connection, lastDisconnect, qr } = update;

    if (qr) {
      try {
        state.lastQrDataUrl = await QRCode.toDataURL(qr, { margin: 1, scale: 6, errorCorrectionLevel: 'M' });
        state.lastQrAt = new Date().toISOString();
        state.qrAvailable = true;
        state.status = 'connecting';
      } catch (e) {
        state.lastError = e.message;
      }
    }

    if (connection === 'open') {
      state.status = 'connected';
      state.qrAvailable = false;
      state.lastQrDataUrl = null;
      state.connectedAt = new Date().toISOString();
      state.reconnectAttempts = 0;
      state.lastError = null;
      const meId = normJid(sock.user?.id || '');
      state.phone = meId ? digitsOnly(meId.split('@')[0]) : null;
      state.pushName = sock.user?.name || sock.user?.notify || null;

      // Sync participating groups directory immediately
      refreshGroupDirectory()
        .then(async (groups) => {
          try {
            await fetch(`${FLASK_URL}/api/whatsapp/internal/groups`, {
              method: 'POST',
              headers: {
                'Content-Type': 'application/json',
                'X-WA-Bridge-Secret': BRIDGE_SECRET,
              },
              body: JSON.stringify({ groups }),
            });
          } catch (_) {}
        })
        .catch(() => {});
    } else if (connection === 'close') {
      const code = lastDisconnect?.error?.output?.statusCode;
      const errMsg = lastDisconnect?.error?.message || `Disconnected (${code || 'unknown'})`;
      state.lastError = errMsg;
      if (code === DisconnectReason.loggedOut) {
        state.status = 'logged_out';
        state.qrAvailable = false;
        state.lastQrDataUrl = null;
        try {
          fs.rmSync(AUTH_DIR, { recursive: true, force: true });
          fs.mkdirSync(AUTH_DIR, { recursive: true });
        } catch (_) {}
      } else {
        state.status = 'disconnected';
        scheduleReconnect();
      }
    }
  });

  sock.ev.on('groups.upsert', (groups) => {
    for (const g of groups || []) {
      if (g?.id && g?.subject) groupTitles.set(normJid(g.id), g.subject);
    }
  });

  sock.ev.on('groups.update', (updates) => {
    for (const u of updates || []) {
      if (u?.id && u?.subject) groupTitles.set(normJid(u.id), u.subject);
    }
  });

  sock.ev.on('messaging-history.set', async ({ chats, messages }) => {
    for (const c of chats || []) {
      if (c?.id && (c?.name || c?.subject)) {
        groupTitles.set(normJid(c.id), c.name || c.subject);
      }
    }
    for (const m of messages || []) {
      await ingestWaMessage(m);
    }
  });

  sock.ev.on('messages.upsert', async ({ messages }) => {
    for (const m of messages || []) {
      await ingestWaMessage(m);
    }
  });
}

async function disconnectWhatsApp(wipeAuth = false) {
  clearReconnect();
  connectGeneration += 1;
  if (sock) {
    try {
      if (wipeAuth) await sock.logout();
    } catch (_) {}
    try {
      sock.ev.removeAllListeners();
      sock.end?.(new Error('Disconnected by operator'));
    } catch (_) {}
    sock = null;
  }
  state.status = wipeAuth ? 'logged_out' : 'disconnected';
  state.qrAvailable = false;
  state.lastQrDataUrl = null;
  state.phone = null;
  state.pushName = null;
  if (wipeAuth) {
    try {
      fs.rmSync(AUTH_DIR, { recursive: true, force: true });
      fs.mkdirSync(AUTH_DIR, { recursive: true });
    } catch (_) {}
  }
}

const app = express();
app.use(express.json({ limit: '1mb' }));

function requireBridgeAuth(req, res, next) {
  const hdr = req.headers['x-wa-bridge-secret'] || '';
  if (BRIDGE_SECRET && hdr !== BRIDGE_SECRET) {
    return res.status(401).json({ ok: false, error: 'Unauthorized bridge request' });
  }
  next();
}

app.get('/health', (_req, res) => {
  res.json({ ok: true, service: 'ngnc-whatsapp-bridge', status: state.status });
});

app.get('/status', requireBridgeAuth, (_req, res) => {
  res.json({
    ok: true,
    status: state.status,
    phone: state.phone,
    pushName: state.pushName,
    qrAvailable: state.qrAvailable,
    lastQrAt: state.lastQrAt,
    connectedAt: state.connectedAt,
    lastError: state.lastError,
  });
});

app.get('/qr', requireBridgeAuth, (_req, res) => {
  res.json({
    ok: true,
    status: state.status,
    qr: state.lastQrDataUrl,
    qrAvailable: state.qrAvailable,
    phone: state.phone,
    pushName: state.pushName,
    lastError: state.lastError,
    generated_at: state.lastQrAt,
  });
});

app.post('/connect', requireBridgeAuth, async (_req, res) => {
  try {
    await connectWhatsApp();
    res.json({ ok: true, status: state.status });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.post('/disconnect', requireBridgeAuth, async (_req, res) => {
  await disconnectWhatsApp(false);
  res.json({ ok: true, status: state.status });
});

app.post('/logout', requireBridgeAuth, async (_req, res) => {
  await disconnectWhatsApp(true);
  res.json({ ok: true, status: state.status });
});

app.get('/groups', requireBridgeAuth, async (req, res) => {
  try {
    if (String(req.query.refresh || '') === '1') {
      liveGroupsCache.at = 0;
    }
    const groups = await refreshGroupDirectory();
    res.json({ ok: true, groups });
  } catch (err) {
    res.status(503).json({ ok: false, error: err.message, groups: liveGroupsCache.data || [] });
  }
});

app.post('/send', requireBridgeAuth, async (req, res) => {
  try {
    if (!sock || state.status !== 'connected') {
      return res.status(503).json({ ok: false, error: 'WhatsApp is not connected' });
    }
    const jid = normJid(req.body?.jid || '');
    const text = String(req.body?.text || '').trim();
    if (!jid || !text) {
      return res.status(400).json({ ok: false, error: 'jid and text are required' });
    }
    const sent = await sock.sendMessage(jid, { text });
    const title = jid.endsWith('@g.us') ? await resolveGroupTitle(jid) : jid.split('@')[0];
    enqueueIngest({
      wa_message_id: sent?.key?.id || `out_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`,
      chat_jid: jid,
      chat_title: title,
      is_group: jid.endsWith('@g.us'),
      sender_jid: state.phone ? `${state.phone}@s.whatsapp.net` : 'self',
      sender_phone: state.phone || '',
      sender_name: state.pushName || 'NGNC Operator',
      direction: 'out',
      msg_type: 'text',
      body: text,
      msg_timestamp: Math.floor(Date.now() / 1000),
    });
    res.json({ ok: true, wa_message_id: sent?.key?.id || null });
  } catch (err) {
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.post('/sync', requireBridgeAuth, async (req, res) => {
  try {
    if (!sock || state.status !== 'connected') {
      return res.status(503).json({ ok: false, error: 'WhatsApp is not connected' });
    }
    const groups = await refreshGroupDirectory();
    res.json({ ok: true, groups_refreshed: groups.length });
  } catch (err) {
    res.status(503).json({ ok: false, error: err.message });
  }
});

app.listen(PORT, '127.0.0.1', () => {
  console.log(`NGNC WhatsApp Bridge listening on http://127.0.0.1:${PORT}`);
  // Auto-resume if prior auth_state creds already exist on disk
  if (fs.existsSync(path.join(AUTH_DIR, 'creds.json'))) {
    connectWhatsApp().catch((e) => {
      state.lastError = e.message;
    });
  }
});
