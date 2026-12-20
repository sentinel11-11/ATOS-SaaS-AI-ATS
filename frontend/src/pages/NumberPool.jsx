import React, { useState, useEffect, useRef } from 'react';
import { Plus, Shield, Power, Trash2, Edit2, ShieldAlert, PhoneCall, RefreshCw, Sliders } from 'lucide-react';
import { api } from '../api';
import Modal from '../components/Modal';

const validCooldown = (value) => Number.isInteger(value) && value >= 0 && value <= 86400;
const validQuotaCooldown = (value) => Number.isInteger(value) && value >= 0 && value <= 604800;

export default function NumberPool({ addToast, refreshKey, isAdmin=true }) {
  const [numbers, setNumbers] = useState([]);
  const [loading, setLoading] = useState(true);
  const readVersion = useRef(0);
  const inFlightReads = useRef(0);

  // Modals
  const [showAddModal, setShowAddModal] = useState(false);
  const [editingNumber, setEditingNumber] = useState(null);

  const [newNumber, setNewContactNumber] = useState({
    phone: '',
    label: '',
    provider: 'multicom_ami',
    kind: 'sip',
    daily_limit: 150,
    quota_cooldown_seconds: 3600,
    weight: 1,
    cooldown_seconds: 60,
  });

  const loadNumbers = async (silent = false) => {
    if (silent && inFlightReads.current) return;
    const version = ++readVersion.current;
    inFlightReads.current += 1;
    if (!silent) setLoading(true);
    let res;
    try {
      res = await api('/numbers', { cache: false });
    } finally {
      inFlightReads.current -= 1;
    }
    if (version !== readVersion.current) return;
    if (res && res.numbers) {
      setNumbers(Array.isArray(res.numbers) ? res.numbers : []);
    }
    setLoading(false);
  };

  useEffect(() => {
    loadNumbers();
    const timer = setInterval(() => loadNumbers(true), 5000);
    return () => {
      clearInterval(timer);
      readVersion.current += 1;
    };
  }, [refreshKey]);

  const handleToggleActive = async (id, currentActive, verified, provider) => {
    if (provider === 'multicom_ami' && !currentActive && !verified) {
      addToast('Сначала подтвердите А-номер в настройках карточки после проверки с Мультикомом', 'warn');
      return;
    }
    const res = await api('/numbers/save', {
      body: { id, active: !currentActive },
    });

    if (res && res.ok) {
      addToast(`Номер ${!currentActive ? 'включен' : 'отключен'}`, 'ok');
      loadNumbers();
    } else {
      addToast('Ошибка изменения статуса', 'err');
    }
  };

  const handleToggleQuarantine = async (id, currentQuarantined) => {
    const res = await api('/numbers/quarantine', {
      body: { id, on: !currentQuarantined },
    });

    if (res && res.ok) {
      addToast(`Карантин ${!currentQuarantined ? 'установлен' : 'снят'}`, 'ok');
      loadNumbers();
    } else {
      addToast('Ошибка смены карантина', 'err');
    }
  };

  const handleResetCounters = async () => {
    const res = await api('/numbers/reset', { method: 'POST', body: {} });
    if (res && res.ok) {
      addToast('Начат новый период статистики', 'ok');
      loadNumbers();
    } else {
      addToast('Ошибка сброса счётчиков', 'err');
    }
  };

  const handleAddNumber = async () => {
    if (!newNumber.phone) return addToast('Укажите номер телефона', 'warn');
    if (!validCooldown(newNumber.cooldown_seconds)) {
      return addToast('Охлаждение должно быть целым числом от 0 до 86400 секунд', 'warn');
    }
    if (!validQuotaCooldown(newNumber.quota_cooldown_seconds)) {
      return addToast('Охлаждение после лимита должно быть целым числом от 0 до 604800 секунд', 'warn');
    }

    const res = await api('/numbers/save', {
      body: {
        number: newNumber.phone,
        label: newNumber.label,
        provider: newNumber.provider,
        kind: newNumber.kind,
        daily_limit: newNumber.daily_limit,
        weight: newNumber.weight,
        cooldown_seconds: newNumber.cooldown_seconds,
        quota_cooldown_seconds: newNumber.quota_cooldown_seconds,
      },
    });

    if (res && res.ok) {
      addToast('Номер добавлен в пул', 'ok');
      setShowAddModal(false);
      setNewContactNumber({ phone: '', label: '', provider: 'multicom_ami', kind: 'sip', daily_limit: 150, weight: 1, cooldown_seconds: 60, quota_cooldown_seconds: 3600 });
      loadNumbers();
    } else {
      addToast('Ошибка добавления: ' + (res?.error || '?'), 'err');
    }
  };

  const handleSaveEditedNumber = async () => {
    if (!editingNumber) return;
    const cooldown = editingNumber.cooldown_seconds ?? 60;
    const quotaCooldown = editingNumber.quota_cooldown_seconds ?? 3600;
    if (!validQuotaCooldown(quotaCooldown)) {
      return addToast('Охлаждение после лимита должно быть целым числом от 0 до 604800 секунд', 'warn');
    }
    if (!validCooldown(cooldown)) {
      return addToast('Охлаждение должно быть целым числом от 0 до 86400 секунд', 'warn');
    }
    if (editingNumber.provider === 'multicom_ami' && editingNumber.active && !editingNumber.verified) {
      return addToast('Неподтверждённый номер нельзя включить в ротацию', 'warn');
    }

    const res = await api('/numbers/save', {
      body: {
        id: editingNumber.id,
        label: editingNumber.label,
        provider: editingNumber.provider,
        kind: editingNumber.kind,
        daily_limit: editingNumber.daily_limit,
        weight: editingNumber.weight,
        cooldown_seconds: cooldown,
        quota_cooldown_seconds: quotaCooldown,
        active: editingNumber.active,
        verified: editingNumber.verified,
        enabled_outgoing: editingNumber.enabled_outgoing,
        quarantined: editingNumber.quarantined,
      },
    });

    if (res && res.ok) {
      addToast('Настройки номера сохранены', 'ok');
      setEditingNumber(null);
      loadNumbers();
    } else {
      addToast('Ошибка сохранения карточки номера', 'err');
    }
  };

  const handleDeleteNumber = async (id) => {
    if (!window.confirm('Удалить номер из пула?')) return;
    const res = await api('/numbers/delete', { body: { id } });
    if (res && res.ok) {
      addToast('Номер удален из пула', 'ok');
      loadNumbers();
    } else {
      addToast('Ошибка удаления', 'err');
    }
  };

  const numbersList = Array.isArray(numbers) ? numbers : [];

  return (
    <div className="rats-numbers">
      <div className="row"><div><h1>Пул исходящих А-номеров</h1><small>В пуле {numbersList.length}　Подтверждены {numbersList.filter(n=>n.verified).length}　Доступны по лимитам {numbersList.filter(n=>n.active&&n.verified&&!n.quarantined&&n.enabled_outgoing!==false&&!n.cooling&&(n.cycle_count??n.daily_count??0)<(n.daily_limit||150)).length}</small></div>
        {isAdmin&&<div className="actions"><button onClick={handleResetCounters}>Сбросить счётчики периода</button><button className="hot" aria-label="Добавить номер в пул" onClick={()=>setShowAddModal(true)}>＋ Добавить номер</button></div>}
      </div>
      <div className="pool6 numbers-grid">
        {loading?<div className="empty-state">Загрузка номеров пула…</div>:!numbersList.length?<div className="empty-state">В пуле нет номеров.</div>:numbersList.map(n=><article key={n.id} className={`card line6${n.quarantined?' hold':''}`}>
          <div className="line"><h2>{n.number||n.phone||'Без номера'}</h2>{isAdmin&&<div className="actions"><button type="button" className="ic6" title="Настройки карточки номера" aria-label="Настройки карточки номера" onClick={()=>setEditingNumber({...n})}><Sliders size={17}/></button><button type="button" className="ic6" title="Удалить номер" aria-label="Удалить номер" onClick={()=>handleDeleteNumber(n.id)}><Trash2 size={17}/></button></div>}</div>
          <div className="state6"><span className={n.active?'good':'muted'}>● {n.active?'Активен':'Отключён'}</span>{n.quarantined&&<span className="bad">Карантин</span>}{!n.verified&&<span className="bad">Не подтверждён</span>}{n.cooling&&<span className="out">Остывает{n.cooldown_remaining_seconds!=null?` · ${n.cooldown_remaining_seconds} с`:''}</span>}{(n.cycle_count??n.daily_count??0)>=(n.daily_limit||150)&&<span className="bad">Лимит исчерпан</span>}</div>
          <div className="spec6">
            {[
              ['Метка',n.label||'—'],['Провайдер',n.provider],['Лимит до охлаждения',`${n.cycle_count??n.daily_count??0} / ${n.daily_limit||150}`],['Вес в ротации',n.weight||1],
              [isAdmin?'Попыток всего':'Моих попыток',n.dialed_total||0],[isAdmin?'Ответов сети':'Моих ответов сети',n.answered_total||0],['Пауза между попытками',`${n.cooldown_seconds??60} с`],['Охлаждение',`${n.quota_cooldown_seconds??3600} с`],['Попыток за период',n.since_reset_count??n.dialed_total??0],
            ].map(([label,value])=><div key={label}><small>{label}</small>{value}</div>)}
            <progress aria-label="Использование лимита линии" max={n.daily_limit||150} value={Math.min(n.daily_limit||150,n.cycle_count??n.daily_count??0)}/>
          </div>
          {isAdmin&&<div className="ops6"><button onClick={()=>handleToggleActive(n.id,n.active,n.verified,n.provider)}>{n.active?'Отключить':'Включить'}</button><button className={n.quarantined?'':'del'} onClick={()=>handleToggleQuarantine(n.id,n.quarantined)}>{n.quarantined?'Снять карантин':'В карантин'}</button></div>}
        </article>)}
      </div>

      {/* Add Number Modal */}
      <Modal isOpen={showAddModal} onClose={() => setShowAddModal(false)} title="Добавить новый номер в пул">
        <div className="flex flex-col gap-4 text-xs">
          <div>
            <label className="font-semibold text-muted block mb-1">Номер телефона (E.164)</label>
            <input
              className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-sm font-mono text-white outline-none focus:border-acc font-bold"
              value={newNumber.phone}
              onChange={(e) => setNewContactNumber({ ...newNumber, phone: e.target.value })}
              placeholder="79260000000"
            />
          </div>

          <div>
            <label className="font-semibold text-muted block mb-1">Метка / Название линии</label>
            <input
              className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
              value={newNumber.label}
              onChange={(e) => setNewContactNumber({ ...newNumber, label: e.target.value })}
              placeholder="Мультиком — основной номер"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="font-semibold text-muted block mb-1">Провайдер телефонии</label>
              <select
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc font-semibold"
                value={newNumber.provider}
                onChange={(e) => setNewContactNumber({ ...newNumber, provider: e.target.value })}
              >
                <option value="megafon_vats">МегаФон ВАТС</option>
                <option value="uis">UIS / Comagic</option>
                <option value="ami">Asterisk AMI</option>
                <option value="multicom">Мультиком (старый формат)</option>
                <option value="multicom_ami">Мультиком SIP / Asterisk (multicom_ami)</option>
              </select>
              <p className="text-[11px] text-muted mt-1 leading-relaxed">
                Для ротации Мультикома через Аsterisk используйте «Мультиком SIP / Asterisk (multicom_ami)».
                Номер необходимо подтвердить и включить после проверки у оператора.
              </p>
            </div>

            <div>
              <label className="font-semibold text-muted block mb-1">Тип линии</label>
              <select
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
                value={newNumber.kind}
                onChange={(e) => setNewContactNumber({ ...newNumber, kind: e.target.value })}
              >
                <option value="mobile">Мобильный</option>
                <option value="landline">Городской (8-800 / 495)</option>
                <option value="sip">SIP-Транк</option>
              </select>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label htmlFor="new-number-limit" className="font-semibold text-muted block mb-1">Лимит до охлаждения</label>
              <input
                id="new-number-limit"
                type="number"
                min="1"
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
                value={newNumber.daily_limit}
                onChange={(e) => setNewContactNumber({ ...newNumber, daily_limit: parseInt(e.target.value) || 150 })}
              />
            </div>

            <div>
              <label className="font-semibold text-muted block mb-1">Вес в ротации (1–10)</label>
              <input
                type="number"
                min="1"
                max="10"
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
                value={newNumber.weight}
                onChange={(e) => setNewContactNumber({ ...newNumber, weight: parseInt(e.target.value) || 1 })}
              />
              <p className="text-[11px] text-muted mt-1">Вес задаёт относительную долю попыток среди доступных номеров.</p>
            </div>
            <div>
              <label htmlFor="new-number-cooldown" className="font-semibold text-muted block mb-1">Пауза между попытками, секунд</label>
              <input
                id="new-number-cooldown"
                type="number"
                min="0"
                max="86400"
                step="1"
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
                value={newNumber.cooldown_seconds}
                onChange={(e) => setNewContactNumber({ ...newNumber, cooldown_seconds: e.target.value === '' ? '' : Number(e.target.value) })}
              />
              <p className="text-[11px] text-muted mt-1">Минимальный интервал от начала предыдущей попытки с этого А-номера.</p>
            </div>
            <div>
              <label htmlFor="new-number-quota-cooldown" className="font-semibold text-muted block mb-1">Охлаждение после лимита, секунд</label>
              <input id="new-number-quota-cooldown" type="number" min="0" max="604800" step="1"
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
                value={newNumber.quota_cooldown_seconds ?? 3600}
                onChange={(e) => setNewContactNumber({ ...newNumber, quota_cooldown_seconds: e.target.value === '' ? '' : Number(e.target.value) })} />
              <p className="text-[11px] text-muted mt-1">После охлаждения счётчик сбрасывается. 3600 секунд = 1 час.</p>
            </div>
          </div>

          <div className="flex items-center justify-end gap-3 mt-4 pt-4 border-t border-line">
            <button onClick={() => setShowAddModal(false)} className="px-4 py-2 rounded-xl bg-line/50 hover:bg-line text-white">
              Отмена
            </button>
            <button onClick={handleAddNumber} className="px-5 py-2 rounded-xl bg-gradient-to-r from-[#5b8cff] to-[#3d6bff] font-bold text-white shadow-lg">
              Сохранить номер
            </button>
          </div>
        </div>
      </Modal>

      {/* Edit Full Number Card Modal */}
      <Modal
        isOpen={!!editingNumber}
        onClose={() => setEditingNumber(null)}
        title={`Полная настройка карточки номера: ${editingNumber?.number || editingNumber?.phone}`}
      >
        {editingNumber && (
          <div className="flex flex-col gap-4 text-xs">
            <div>
              <label className="font-semibold text-muted block mb-1">Метка / Название линии</label>
              <input
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc font-semibold"
                value={editingNumber.label || ''}
                onChange={(e) => setEditingNumber({ ...editingNumber, label: e.target.value })}
                placeholder="Сим-1 МегаФон Москва"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="font-semibold text-muted block mb-1">Провайдер телефонии</label>
                <select
                  className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc font-semibold"
                  value={editingNumber.provider || 'multicom_ami'}
                  onChange={(e) => setEditingNumber({ ...editingNumber, provider: e.target.value })}
                >
                  <option value="megafon_vats">МегаФон ВАТС</option>
                  <option value="uis">UIS / Comagic</option>
                  <option value="ami">Asterisk AMI</option>
                  <option value="multicom">Мультиком (старый формат)</option>
                  <option value="multicom_ami">Мультиком SIP / Asterisk (multicom_ami)</option>
                </select>
              </div>

              <div>
                <label className="font-semibold text-muted block mb-1">Тип линии</label>
                <select
                  className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
                  value={editingNumber.kind || 'mobile'}
                  onChange={(e) => setEditingNumber({ ...editingNumber, kind: e.target.value })}
                >
                  <option value="mobile">Мобильный</option>
                  <option value="landline">Городской (8-800 / 495)</option>
                  <option value="sip">SIP-Транк</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label htmlFor="edit-number-limit" className="font-semibold text-muted block mb-1">Лимит до охлаждения</label>
                <input
                  id="edit-number-limit"
                  type="number"
                  min="1"
                  className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc font-semibold"
                  value={editingNumber.daily_limit || 150}
                  onChange={(e) => setEditingNumber({ ...editingNumber, daily_limit: parseInt(e.target.value) || 150 })}
                />
              </div>

              <div>
                <label className="font-semibold text-muted block mb-1">Вес в ротации (1–10)</label>
                <input
                  type="number"
                  min="1"
                  max="10"
                  className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc font-semibold"
                  value={editingNumber.weight || 1}
                  onChange={(e) => setEditingNumber({ ...editingNumber, weight: parseInt(e.target.value) || 1 })}
                />
                <p className="text-[11px] text-muted mt-1">Вес задаёт относительную долю попыток среди доступных номеров.</p>
              </div>
              <div>
                <label htmlFor="edit-number-cooldown" className="font-semibold text-muted block mb-1">Пауза между попытками, секунд</label>
                <input
                  id="edit-number-cooldown"
                  type="number"
                  min="0"
                  max="86400"
                  step="1"
                  className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc font-semibold"
                  value={editingNumber.cooldown_seconds ?? 60}
                  onChange={(e) => setEditingNumber({ ...editingNumber, cooldown_seconds: e.target.value === '' ? '' : Number(e.target.value) })}
                />
                <p className="text-[11px] text-muted mt-1">Минимальный интервал от начала предыдущей попытки с этого А-номера.</p>
              </div>
            <div>
              <label htmlFor="edit-number-quota-cooldown" className="font-semibold text-muted block mb-1">Охлаждение после лимита, секунд</label>
              <input id="edit-number-quota-cooldown" type="number" min="0" max="604800" step="1"
                className="w-full bg-[#0a1628] border border-line2 rounded-xl px-3 py-2 text-white outline-none focus:border-acc"
                value={editingNumber.quota_cooldown_seconds ?? 3600}
                onChange={(e) => setEditingNumber({ ...editingNumber, quota_cooldown_seconds: e.target.value === '' ? '' : Number(e.target.value) })} />
              <p className="text-[11px] text-muted mt-1">После охлаждения счётчик сбрасывается. 3600 секунд = 1 час.</p>
            </div>
            </div>

            <div className="flex flex-col gap-2 pt-2 border-t border-line">
              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={!!editingNumber.verified}
                  onChange={(e) => {
                    if (e.target.checked && !window.confirm(
                      'Этот А-номер закреплён за вашим SIP-транком Мультикома и разрешён как исходящий Caller ID. Подтвердить проверку?'
                    )) return;
                    setEditingNumber({ ...editingNumber, verified: e.target.checked, active: e.target.checked ? editingNumber.active : false });
                  }}
                  className="accent-acc w-4 h-4"
                />
                <span className="text-white font-medium">А-номер подтверждён у оператора</span>
              </label>

              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={!!editingNumber.active}
                  onChange={(e) => setEditingNumber({ ...editingNumber, active: e.target.checked })}
                  className="accent-acc w-4 h-4"
                />
                <span className="text-white font-medium">Активен (участвует в ротации исходящих)</span>
              </label>

              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={editingNumber.enabled_outgoing !== false}
                  onChange={(e) => setEditingNumber({ ...editingNumber, enabled_outgoing: e.target.checked })}
                  className="accent-acc w-4 h-4"
                />
                <span className="text-white font-medium">Исходящие вызовы разрешены</span>
              </label>

              <label className="flex items-center gap-2 cursor-pointer">
                <input
                  type="checkbox"
                  checked={!!editingNumber.quarantined}
                  onChange={(e) => setEditingNumber({ ...editingNumber, quarantined: e.target.checked })}
                  className="accent-bad w-4 h-4"
                />
                <span className="text-bad font-medium">В карантине (заблокирован из-за жалоб/антиспама)</span>
              </label>
            </div>

            <div className="flex items-center justify-end gap-3 mt-4 pt-4 border-t border-line">
              <button
                type="button"
                onClick={() => setEditingNumber(null)}
                className="px-4 py-2 rounded-xl bg-line/50 hover:bg-line text-white font-semibold"
              >
                Отмена
              </button>
              <button
                type="button"
                onClick={handleSaveEditedNumber}
                className="px-5 py-2 rounded-xl bg-gradient-to-r from-[#5b8cff] to-[#3d6bff] font-bold text-white shadow-lg shadow-acc/30"
              >
                Сохранить настройки
              </button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
