// Принимает запросы сайтов от Chrome и показывает окно «Разрешить?».
// Chromium хранит этот файл в профиле и новую версию с диска сам не берёт. При правке менять и имя файла, и version в manifest.json.
import {vault} from './core.js';
const api = chrome.webAuthenticationProxy, DENIED = {name: 'NotAllowedError', message: 'Запрос отклонён'};
let chain = Promise.resolve();
const serial = fn => (chain = chain.then(fn, fn).catch(e => console.warn(e)));
const pending = async () => (await chrome.storage.session.get('pending')).pending || {};

async function finish(id, out) {
  const p = await pending(), r = p[id];
  if (!r) return;
  delete p[id];
  await chrome.storage.session.set({pending: p});
  const msg = {requestId: Number(id)};
  if (out.response) msg.responseJson = JSON.stringify(out.response); else msg.error = out.error || DENIED;
  await (r.kind === 'create' ? api.completeCreateRequest(msg) : api.completeGetRequest(msg));
}
const ask = (kind, r) => serial(async () => {
  const p = await pending();
  p[r.requestId] = {kind, options: r.requestDetailsJson, win: null};
  await chrome.storage.session.set({pending: p});
  try {
    const w = await chrome.windows.create({url: `app.html?request=${r.requestId}`, type: 'popup', width: 460, height: 480, focused: true});
    p[r.requestId].win = w.id;
    await chrome.storage.session.set({pending: p});
  } catch (e) { await finish(r.requestId, {}); throw e; }
});

api.onCreateRequest.addListener(r => ask('create', r));
api.onGetRequest.addListener(r => ask('get', r));
api.onIsUvpaaRequest.addListener(r => api.completeIsUvpaaRequest({requestId: r.requestId, isUvpaa: true}));
api.onRequestCanceled.addListener(id => serial(async () => {
  const p = await pending(), r = p[id];
  if (!r) return;
  delete p[id];
  await chrome.storage.session.set({pending: p});
  if (r.win) await chrome.windows.remove(r.win).catch(() => {});
}));
chrome.windows.onRemoved.addListener(win => serial(async () => {
  for (const [id, r] of Object.entries(await pending())) if (r.win === win) await finish(id, {});
}));

async function sync() {
  const {off} = await chrome.storage.local.get('off');
  const err = off ? await api.detach() : await api.attach();
  await chrome.storage.session.set({attachError: !off && err ? String(err) : ''});
}
chrome.runtime.onMessage.addListener((m, sender, reply) => {
  if (sender.id !== chrome.runtime.id) return;
  if (m.type === 'answer') serial(() => finish(m.id, m)).then(() => reply(true));
  else if (m.type === 'sync') sync().then(() => reply(true));
  else return;
  return true;
});
chrome.runtime.onConnect.addListener(port => port.onMessage.addListener(() => {})); // окно держит нас активными
chrome.alarms.onAlarm.addListener(a => { if (a.name === 'lock') vault.lock(); });

async function openMain() {
  const url = chrome.runtime.getURL('app.html');
  const [tab] = (await chrome.runtime.getContexts({contextTypes: ['TAB']})).filter(c => c.documentUrl === url);
  if (tab) return chrome.windows.update(tab.windowId, {focused: true});
  return chrome.windows.create({url: 'app.html', type: 'popup', width: 720, height: 620});
}
chrome.action.onClicked.addListener(openMain);
// Окно не открываем по onInstalled: Chromium грузит нас через --load-extension и шлёт «install» при каждом запуске.
chrome.runtime.onStartup.addListener(() => {});
sync();
