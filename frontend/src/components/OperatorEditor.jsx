import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { api } from '../api';
import Modal from './Modal';

const inputClass = 'w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc';

export default function OperatorEditor({ user, onClose, onSaved, addToast }) {
  // Keep the draft here: typing must not render the provider settings and CRM directories.
  const [draft, setDraft] = useState(() => ({
    login: user.login || '', name: user.op_name || user.name || '',
    ext: user.ext || user.extension || '', role: user.role || 'operator',
    active: user.active !== false && user.active !== 0, password: '',
  }));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const pending = useRef(false);

  useEffect(() => {
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => { document.body.style.overflow = previous; };
  }, []);

  const update = (key, value) => setDraft(current => ({...current, [key]: value}));
  const close = () => { if (!pending.current) onClose(); };
  const save = async event => {
    event.preventDefault();
    if (pending.current) return;
    const login = draft.login.trim().toLowerCase();
    if (!login) { setError('Укажите логин пользователя'); return; }
    if ((!user.id || draft.password) && draft.password.length < 12) {
      setError('Пароль пользователя — минимум 12 символов');
      return;
    }
    pending.current = true;
    setSaving(true);
    setError('');
    let result;
    try {
      result = await api('/users/save', {body: {
        id: user.id || 0, login, name: draft.name, ext: draft.ext,
        megafon_user: user.megafon_user || '', role: draft.role,
        password: draft.password, active: draft.active,
      }});
    } catch {
      result = {ok: false, error: 'Сервер недоступен. Повторите сохранение.'};
    } finally {
      pending.current = false;
      setSaving(false);
    }
    if (!result?.ok) {
      setError(result?.detail || result?.error || 'Не удалось сохранить пользователя');
      return;
    }
    addToast('Пользователь сохранён', 'ok');
    onClose();
    onSaved();
  };

  // A body portal keeps this small overlay outside the long, filtered Settings surface.
  return createPortal(
    <Modal isOpen onClose={close} closeDisabled={saving} blurBackdrop={false}
      title={user.id ? `Пользователь @${user.login}` : 'Новый пользователь / оператор'}>
      <form onSubmit={save} noValidate className="flex flex-col gap-4 text-xs" aria-busy={saving}>
        <fieldset disabled={saving} className="contents">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="block">
              <span className="font-semibold text-muted block mb-1">Логин (для входа)</span>
              <input autoFocus autoComplete="username" maxLength={120} className={`${inputClass} font-semibold`}
                value={draft.login} onChange={event => update('login', event.target.value)} placeholder="operator2" />
            </label>
            <label className="block">
              <span className="font-semibold text-muted block mb-1">Имя оператора</span>
              <input autoComplete="off" maxLength={120} className={inputClass}
                value={draft.name} onChange={event => update('name', event.target.value)} placeholder="Иван Оператор" />
            </label>
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <label className="block">
              <span className="font-semibold text-muted block mb-1">Роль в системе</span>
              <select className={`${inputClass} font-semibold`} value={draft.role}
                onChange={event => update('role', event.target.value)}>
                <option value="operator">Оператор (принимает звонки)</option>
                <option value="admin">Администратор (полный доступ)</option>
              </select>
            </label>
            <label className="block">
              <span className="font-semibold text-muted block mb-1">Внутренний номер</span>
              <input autoComplete="off" inputMode="numeric" maxLength={20} className={`${inputClass} font-mono`}
                value={draft.ext} onChange={event => update('ext', event.target.value)} placeholder="101" />
            </label>
          </div>
          <label className="block">
            <span className="font-semibold text-muted block mb-1">
              Пароль {user.id ? '(оставить пустым — не менять)' : '(мин. 12 символов)'}
            </span>
            <input type="password" autoComplete="new-password" maxLength={256} className={inputClass}
              value={draft.password} onChange={event => update('password', event.target.value)} placeholder="••••••••" />
          </label>
          <label className="flex items-center gap-2 pt-2 text-white font-medium cursor-pointer">
            <input type="checkbox" checked={draft.active} onChange={event => update('active', event.target.checked)}
              className="accent-acc" />
            Доступ разрешён (активен)
          </label>
        </fieldset>
        {error && <p role="alert" className="text-bad">{error}</p>}
        <div className="flex items-center justify-end gap-3 mt-4 pt-4 border-t border-line">
          <button type="button" disabled={saving} onClick={close}
            className="px-4 py-2 rounded-xl bg-line/50 hover:bg-line text-white font-semibold text-xs disabled:opacity-50">Отмена</button>
          <button type="submit" disabled={saving}
            className="px-5 py-2 rounded-xl bg-gradient-to-r from-[#5b8cff] to-[#3d6bff] hover:brightness-110 text-white font-bold text-xs shadow-lg shadow-acc/30 disabled:opacity-50">
            {saving ? 'Сохранение…' : 'Сохранить пользователя'}
          </button>
        </div>
      </form>
    </Modal>, document.body,
  );
}
