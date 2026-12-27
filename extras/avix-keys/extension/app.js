import * as core from './core.js';
const {vault} = core, $page = document.getElementById('page'), $dlg = document.getElementById('dlg');
const requestId = new URLSearchParams(location.search).get('request');
const DENIED = {error: {name: 'NotAllowedError', message: 'Запрос отклонён'}};
const MIN = 8;

// Маленький конструктор: текст сайта всегда вставляется как текст, не как HTML.
function el(tag, props = {}, ...kids) {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids.filter(k => k != null && k !== false));
  return n;
}
const btn = (text, onclick, cls = '') => el('button', {type: 'button', textContent: text, onclick, className: cls});
const pw = hint => el('input', {type: 'password', placeholder: hint, ariaLabel: hint, autocomplete: 'off'});
const show = (cls, ...kids) => { $page.className = cls; $page.replaceChildren(...kids.filter(Boolean)); };
const day = t => t ? new Date(t * 1000).toLocaleString('ru-RU', {dateStyle: 'short', timeStyle: 'short'}) : 'ещё не было';
const nameOf = k => k.title || k.user || k.display || 'без имени';
const problem = (a, b) => a.length < MIN ? `Нужно не меньше ${MIN} символов` : a !== b ? 'Пароли не совпадают' : null;
const paint = () => new Promise(r => setTimeout(r, 30));

function dialog(title, body, yes, no = 'Отмена', wide) {
  return new Promise(done => {
    const f = el('form', {method: 'dialog'}, el('h1', {textContent: title}), ...body,
      el('div', {className: 'row end'}, no && btn(no, () => $dlg.close('')), el('button', {textContent: yes, value: 'ok', className: 'main'})));
    f.onsubmit = e => { e.preventDefault(); $dlg.close('ok'); };
    $dlg.replaceChildren(f);
    $dlg.onclose = () => done($dlg.returnValue === 'ok');
    $dlg.returnValue = '';
    $dlg.showModal();
  });
}
const text = t => el('p', {textContent: t});
const info = (title, t) => dialog(title, [text(t)], 'Понятно', null);

function pickFile() {
  return new Promise(done => {
    const i = el('input', {type: 'file', accept: '.avix'});
    i.onchange = async () => done(i.files[0] ? new Uint8Array(await i.files[0].arrayBuffer()) : null);
    i.oncancel = () => done(null);
    i.click();
  });
}
async function askCopy() {
  const raw = await pickFile();
  if (!raw) return null;
  const p = pw('Пароль от копии');
  if (!await dialog('Пароль от копии', [p], 'Открыть')) return null;
  try { return {password: p.value, ...await core.openFile(raw, p.value)}; } catch (e) { await info('Копия не открылась', e.message); return null; }
}

// ---------- пароль ----------
async function lockPage(req) {
  const fresh = !await vault.raw(), a = pw('Пароль'), b = fresh && pw('Пароль ещё раз'), err = el('p', {className: 'err', role: 'alert'});
  const go = el('button', {textContent: fresh ? 'Создать' : 'Открыть', className: 'main'});
  const form = el('form', {}, a, b, el('div', {className: 'row'}, go, fresh && btn('У меня есть копия…', restore)), err);
  form.onsubmit = async e => {
    e.preventDefault();
    const bad = fresh && problem(a.value, b.value);
    if (bad) return err.textContent = bad;
    go.disabled = true; err.textContent = 'Проверяю…'; await paint();
    try { await (fresh ? vault.create(a.value) : vault.unlock(a.value)); render(); }
    catch (x) { go.disabled = false; a.value = ''; a.focus(); err.textContent = x instanceof core.BadPassword ? 'Пароль не подошёл. Проверь раскладку и Caps Lock.' : `Не получилось: ${x.message}`; }
  };
  show('narrow', el('h1', {textContent: fresh ? 'Придумай пароль' : 'Введи пароль'}), req && text(`Ключ просит сайт ${core.clientOf(req.options).origin}`),
    fresh && el('p', {className: 'dim', textContent: 'Им зашифрованы ключи. Если забудешь пароль, восстановить их не сможет никто.'}), form);
  a.focus();
}
async function restore() {
  const c = await askCopy();
  if (!c) return;
  await vault.create(c.password, c.keys);
  render();
}

// ---------- запрос сайта ----------
async function requestPage(req, keys) {
  const {kind, options} = req, rp = core.rpOf(kind, options), origin = core.clientOf(options).origin;
  const answer = async out => { await chrome.runtime.sendMessage({type: 'answer', id: requestId, ...out}); window.close(); };
  const stop = (title, t, out = DENIED) => {
    show('narrow', el('h1', {textContent: title}), text(t), el('div', {className: 'row'}, btn('Понятно', () => answer(out), 'main')));
  };
  const act = (yes, fn) => {
    const b = btn(yes, async () => { b.disabled = true; try { await answer({response: await fn()}); } catch (e) { stop('Не получилось', e.message); } }, 'main');
    return el('div', {className: 'row'}, btn('Отклонить', () => answer(DENIED)), b);
  };
  if (kind === 'create') {
    try { core.precheckCreate(options, keys); } catch (e) {
      const out = {error: {name: e.name, message: e.message}};
      return e.name === 'InvalidStateError' ? stop('Ключ уже есть', 'Для этого аккаунта ключ уже сохранён в списке.', out) : answer(out);
    }
    return show('narrow', el('h1', {textContent: 'Создать ключ доступа?'}), text(`Сайт: ${origin}`), text(`Аккаунт: ${options.user.name || options.user.displayName || 'без имени'}`),
      act('Создать', async () => {
        const c = await core.makeCredential(options);
        await vault.change(k => [...k, c.entry]); // сначала сохранить, потом отвечать сайту
        return c.response;
      }));
  }
  const found = core.forSite(keys, rp, options.allowCredentials);
  if (!found.length) return stop('Подходящего ключа нет', core.forSite(keys, rp).length
    ? `Для ${rp} ключ есть, но сайт просит другой: для другого аккаунта или ещё не активный.`
    : `Для ${rp} ключ ещё не создан. Войди обычным способом и создай ключ в настройках безопасности сайта.`);
  let pick = found[0];
  show('narrow', el('h1', {textContent: 'Разрешить вход?'}), text(`Сайт: ${origin}`),
    ...(found.length === 1 ? [text(`Аккаунт: ${nameOf(pick)}`)] : [text('Выбери аккаунт:'), el('div', {}, ...found.map((k, i) =>
      el('label', {className: 'pick'}, el('input', {type: 'radio', name: 'k', checked: !i, onchange: () => pick = k}), ' ' + nameOf(k))))]),
    act('Разрешить', async () => {
      const r = await core.getAssertion(pick, options);
      await vault.change(ks => ks.map(k => k.id === pick.id ? {...k, used: Math.floor(Date.now() / 1000)} : k), false);
      return r;
    }));
}

// ---------- список ----------
async function listPage(keys) {
  const {off, needBackup} = await chrome.storage.local.get(['off', 'needBackup']), {attachError} = await chrome.storage.session.get('attachError');
  const go = url => () => chrome.windows.create({url, type: 'normal'});
  const list = keys.length ? el('ul', {}, ...[...keys].sort((a, b) => (a.rp + nameOf(a)).localeCompare(b.rp + nameOf(b))).map(k => el('li', {},
    el('div', {}, `${k.rp} · ${nameOf(k)}`, el('div', {className: 'dim', textContent: `Создан ${day(k.created)}, последний вход: ${day(k.used)}`})),
    btn('Имя', () => rename(k)), btn('Удалить', () => remove(k)))))
    : el('ul', {}, el('li', {}, el('div', {textContent: 'Ключей пока нет. Открой сайт, войди обычным способом и создай ключ доступа в настройках безопасности. Или добавь ключи из копии.'})));
  show('', el('div', {className: 'row'}, btn('Открыть Telegram', go('https://web.telegram.org/k/'), 'main'), btn('Открыть Google', go('https://myaccount.google.com/signinoptions/passkeys'), 'main'),
      el('span', {className: 'gap'}), btn('?', help), btn('Заблокировать', async () => { await vault.lock(); render(); })),
    attachError && el('div', {className: 'warn', textContent: 'Ключи сейчас не работают: запросы сайтов перехватывает другое расширение. Отключи его и перезапусти Chrome.'}),
    off && el('div', {className: 'warn', textContent: 'Ключи AVIX выключены: сайты пользуются обычными ключами этого компьютера.'}),
    needBackup && el('div', {className: 'warn', textContent: 'Сделай копию: после последней копии ключи изменились. Если удалить расширение, ключи удалятся вместе с ним.'}),
    list,
    el('div', {className: 'row'}, btn('Сделать копию', backup, needBackup ? 'main' : ''), btn('Добавить из копии…', merge), btn('Сменить пароль…', changePw), el('span', {className: 'gap'}),
      btn(off ? 'Включить ключи' : 'Выключить ключи', async () => { await chrome.storage.local.set({off: !off}); await chrome.runtime.sendMessage({type: 'sync'}); render(); })));
}
async function rename(k) {
  const i = el('input', {value: nameOf(k), ariaLabel: 'Имя'});
  if (!await dialog('Имя ключа', [i], 'Сохранить')) return;
  await vault.change(ks => ks.map(x => x.id === k.id ? {...x, title: i.value.trim()} : x)); render();
}
async function remove(k) {
  const p = pw('Пароль');
  if (!await dialog('Удалить ключ навсегда?', [text(`${k.rp}, ${nameOf(k)}. Войти этим ключом больше не получится. Сначала убери его в настройках сайта. Чтобы удалить, введи пароль:`), p], 'Удалить')) return;
  if (!await vault.check(p.value)) return info('Ключ не удалён', 'Пароль не подошёл.');
  await vault.change(ks => ks.filter(x => x.id !== k.id)); render();
}
async function backup() {
  const {raw, count} = await vault.backup(), url = URL.createObjectURL(new Blob([raw], {type: 'application/octet-stream'}));
  const d = new Date(), date = [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(n => String(n).padStart(2, '0')).join('-');
  el('a', {href: url, download: `Ключи-AVIX-${date}.avix`}).click();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
  if (await dialog('Копия отправлена в загрузки', [text(`Ключей в копии: ${count}. Пароль тот же, что сейчас.\n\nПроверь, что файл появился, и перенеси его на другое устройство.`)], 'Файл есть', 'Файла нет')) await chrome.storage.local.set({needBackup: false});
  render();
}
async function merge() {
  const c = await askCopy();
  if (!c) return;
  let n = 0;
  await vault.change(ks => { const have = new Set(ks.map(k => k.id)), add = c.keys.filter(k => !have.has(k.id)); n = add.length; return [...ks, ...add]; });
  await render(); info('Готово', `Добавлено ключей: ${n}.`);
}
async function changePw() {
  const [o, a, b] = [pw('Старый пароль'), pw('Новый пароль'), pw('Новый ещё раз')];
  if (!await dialog('Сменить пароль', [text('Старые копии останутся под старым паролем.'), o, a, b], 'Сменить')) return;
  const bad = problem(a.value, b.value) || (!await vault.check(o.value) && 'Старый пароль не подошёл.');
  if (bad) return info('Пароль не изменён', bad);
  await vault.changePassword(a.value); await render(); info('Готово', 'Пароль изменён. Сделай новую копию.');
}
const help = () => dialog('Как это работает', [
  el('h2', {textContent: 'Вход на сайт'}), text('Нажми на сайте «Войти по ключу». Откроется это окно и спросит разрешение.'),
  el('h2', {textContent: 'Режим инкогнито'}), text('Открой chrome://extensions, у «Ключи AVIX» нажми «Подробнее» и включи «Разрешить использование в режиме инкогнито».'),
  el('h2', {textContent: 'Другой компьютер'}), text('Поставь там это же расширение и добавь ключи из копии .avix. Сами они между компьютерами не переносятся.'),
  el('h2', {textContent: 'Не удаляй расширение без копии'}), text('Ключи хранятся внутри него и удалятся вместе с ним.')], 'Понятно', null);

// ---------- запуск ----------
async function render() {
  let req = null;
  if (requestId) {
    req = ((await chrome.storage.session.get('pending')).pending || {})[requestId];
    if (!req) return window.close();
    req = {...req, options: JSON.parse(req.options)};
  }
  let keys = null;
  try { keys = await vault.keys(); } catch { // пароль как раз меняется: дождаться нового ключа
    await new Promise(r => setTimeout(r, 400));
    try { keys = await vault.keys(); } catch { await vault.lock(); }
  }
  if (!keys) return lockPage(req);
  await vault.touch();
  return req ? requestPage(req, keys) : listPage(keys);
}
if (requestId) { // не дать Chrome усыпить фоновую часть, пока ждём ответа
  let port;
  const ping = () => { try { port = port || chrome.runtime.connect(); port.onDisconnect.addListener(() => port = null); port.postMessage(1); } catch { port = null; } };
  ping(); setInterval(ping, 20000);
}
chrome.storage.onChanged.addListener((c, area) => {
  if (!$dlg.open && !requestId && ((area === 'session' && c.open) || (area === 'local' && c.vault))) render();
});
document.addEventListener('pointerdown', async () => { if (await vault.session()) vault.touch(); });
render();
