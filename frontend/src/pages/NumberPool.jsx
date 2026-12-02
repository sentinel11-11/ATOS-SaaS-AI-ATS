import React, { useState, useEffect, useRef } from 'react';
import { Plus, Shield, Power, Trash2, Edit2, ShieldAlert, PhoneCall, RefreshCw, Sliders } from 'lucide-react';
import { api } from '../api';
import Modal from '../components/Modal';

const validCooldown = (value) => Number.isInteger(value) && value >= 0 && value <= 86400;
const validQuotaCooldown = (value) => Number.isInteger(value) && value >= 0 && value <= 604800;

export default function NumberPool({ addToast, refreshKey }) {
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
    <div className="flex min-w-0 flex-col gap-6 animate-in fade-in duration-200 pb-12">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-xl font-bold text-white">Пул исходящих А-номеров</h1>
          <p className="text-xs text-muted">
            В пуле {numbersList.length} · подтверждены {numbersList.filter((n) => n.verified).length} ·
            активны {numbersList.filter((n) => n.active && n.verified && !n.quarantined && n.enabled_outgoing !== false).length} ·
            доступны по лимитам {numbersList.filter((n) => n.active && n.verified && !n.quarantined && n.enabled_outgoing !== false && !n.cooling && (n.cycle_count ?? n.daily_count ?? 0) < (n.daily_limit || 150)).length}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 max-w-full">
          <button
            onClick={handleResetCounters}
            className="px-3.5 py-2 rounded-xl bg-line/60 hover:bg-line text-white font-semibold text-xs flex items-center gap-1.5 transition-all"
            title="Начать новый период статистики; ограничения номера учитываются отдельно"
          >
            <RefreshCw className="w-3.5 h-3.5 text-acc2" /> Сбросить счётчик периода
          </button>
          <button
            onClick={() => setShowAddModal(true)}
            className="px-4 py-2 rounded-xl bg-gradient-to-r from-[#5b8cff] to-[#3d6bff] font-semibold text-xs text-white shadow-lg shadow-acc/30 flex items-center gap-1.5 hover:brightness-110 transition-all"
          >
            <Plus className="w-4 h-4" /> Добавить номер в пул
          </button>
        </div>
      </div>

      {/* Number Cards Grid */}
      <div className="numbers-grid">
        {loading ? (
          <div className="p-8 text-center text-muted col-span-full animate-pulse">Загрузка номеров пула...</div>
        ) : numbersList.length === 0 ? (
          <div className="glass-panel p-8 rounded-2xl text-center text-dim col-span-full">
            В пуле нет номеров. Добавьте первый номер для исходящих вызовов.
          </div>
        ) : (
          numbersList.map((n) => {
            const phoneStr = n.number || n.phone || 'Без номера';

            return (
              <div
                key={n.id}
                className={`glass-panel min-w-0 p-4 md:p-5 rounded-2xl flex flex-col justify-between gap-4 border transition-all ${
                  n.quarantined
                    ? 'border-bad/40 bg-bad/5'
                    : n.active
                    ? 'border-line hover:border-acc/40'
                    : 'border-line/40 opacity-75'
                }`}
              >
                <div className="flex min-w-0 items-start justify-between gap-2">
                  <div className="min-w-0">
                    {/* Large Visible Phone Number */}
                    <b className="text-lg xl:text-xl font-mono text-white block tracking-wide break-all">{phoneStr}</b>
                    <div className="flex items-center gap-1.5 mt-1.5 flex-wrap">
                      <span
                        className={`px-2.5 py-0.5 rounded-full text-[11px] font-bold ${
                          n.active ? 'bg-ok/20 text-ok border border-ok/30' : 'bg-bad/20 text-bad border border-bad/30'
                        }`}
                      >
                        {n.active ? 'Активен' : 'Отключен'}
                      </span>

                      {!n.verified && (
                        <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold border border-warn/30 bg-warn/10 text-warn">
                          Не подтверждён
                        </span>
                      )}

                      {n.quarantined && (
                        <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-bad text-white flex items-center gap-1">
                          <ShieldAlert className="w-3 h-3" /> Карантин (ЧС)
                        </span>
                      )}

                      {n.cooling && (
                        <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-warn/20 text-warn border border-warn/30">
                          Остывает{n.cooldown_remaining_seconds != null ? ` · ${n.cooldown_remaining_seconds} с` : ''}
                        </span>
                      )}
                      {(n.cycle_count ?? n.daily_count ?? 0) >= n.daily_limit && (
                        <span className="px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-warn/20 text-warn border border-warn/30">
                          Лимит до охлаждения исчерпан
                        </span>
                      )}
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-1">
                    <button
                      onClick={() => setEditingNumber({ ...n })}
                      className="p-1.5 rounded-lg text-muted hover:text-white hover:bg-line/60 transition-colors"
                      title="Настройки карточки номера"
                    >
                      <Sliders className="w-4 h-4" />
                    </button>
                    <button
                      onClick={() => handleDeleteNumber(n.id)}
                      className="p-1.5 rounded-lg text-muted hover:text-bad hover:bg-bad/10 transition-colors"
                      title="Удалить номер"
                    >
                      <Trash2 className="w-4 h-4" />
                    </button>
                  </div>
                </div>

                {/* Card Full Details */}
                <div className="number-details p-3 rounded-xl bg-[#081221] border border-line/60 grid grid-cols-2 gap-2 text-xs">
                  <div>
                    <span className="text-dim text-[11px] block">Метка</span>
                    <span className="font-semibold text-white truncate block">{n.label || '—'}</span>
                  </div>

                  <div>
                    <span className="text-dim text-[11px] block">Провайдер</span>
                    <span className="font-semibold text-acc2 block">{n.provider}</span>
                  </div>

                  <div>
                    <span className="text-dim text-[11px] block">Лимит до охлаждения</span>
                    <span className="font-semibold text-white">
                      {n.cycle_count ?? n.daily_count ?? 0} / {n.daily_limit || 150}
                    </span>
                  </div>

                  <div>
                    <span className="text-dim text-[11px] block">Вес в ротации</span>
                    <span className="font-semibold text-white">{n.weight || 1}</span>
                  </div>

                  <div>
                    <span className="text-dim text-[11px] block">Попыток всего</span>
                    <span className="font-semibold text-muted">{n.dialed_total || 0}</span>
                  </div>

                  <div>
                    <span className="text-dim text-[11px] block">Ответов сети</span>
                    <span className="font-semibold text-ok">{n.answered_total || 0}</span>
                  </div>
                  <div>
                    <span className="text-dim text-[11px] block">Пауза между попытками</span>
                    <span className="font-semibold text-white">{n.cooldown_seconds ?? 60} с</span>
                  </div>
                  <div>
                    <span className="text-dim text-[11px] block">Охлаждение после лимита</span>
                    <span className="font-semibold text-white">{n.quota_cooldown_seconds ?? 3600} с</span>
                  </div>
                  <div>
                    <span className="text-dim text-[11px] block">Попыток за период</span>
                    <span className="font-semibold text-muted">{n.since_reset_count ?? n.dialed_total ?? 0}</span>
                  </div>
                </div>

                {/* Quick Action Buttons */}
                <div className="pt-3 border-t border-line grid grid-cols-2 gap-2">
                  <button
                    onClick={() => handleToggleActive(n.id, n.active, n.verified, n.provider)}
                    className={`py-2 rounded-xl font-bold text-xs flex items-center justify-center gap-1 transition-all ${
                      n.active ? 'bg-warn/20 hover:bg-warn/30 text-warn' : 'bg-ok/20 hover:bg-ok/30 text-ok'
                    }`}
                  >
                    <Power className="w-3.5 h-3.5" /> {n.active ? 'Отключить' : 'Включить'}
                  </button>

                  <button
                    onClick={() => handleToggleQuarantine(n.id, n.quarantined)}
                    className={`py-2 rounded-xl font-bold text-xs flex items-center justify-center gap-1 transition-all ${
                      n.quarantined ? 'bg-ok/20 hover:bg-ok/30 text-ok' : 'bg-bad/20 hover:bg-bad/30 text-bad'
                    }`}
                  >
                    <ShieldAlert className="w-3.5 h-3.5" /> {n.quarantined ? 'Снять ЧС' : 'В Карантин'}
                  </button>
                </div>
              </div>
            );
          })
        )}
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
