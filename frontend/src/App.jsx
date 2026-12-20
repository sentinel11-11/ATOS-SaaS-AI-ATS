import React, { useState, useEffect, useCallback } from 'react';
import { useLiveUpdates } from './useLiveUpdates';
import { api, getToken, getUser, setSession, invalidateApiCache } from './api';
import { useSSE } from './useSSE';
import Sidebar from './components/Sidebar';
import Topbar from './components/Topbar';
import ToastContainer from './components/ToastContainer';

import AuthGate from './pages/AuthGate';
import Dashboard from './pages/Dashboard';
import Campaigns from './pages/Campaigns';
import Journal from './pages/Journal';
import NumberPool from './pages/NumberPool';
import Operators from './pages/Operators';
import Reports from './pages/Reports';
import Settings from './pages/Settings';

const ADMIN_TABS = new Set(['reports', 'settings']);

export default function App() {
  const [user, setUser] = useState(() => getUser());
  const [token, setToken] = useState(() => getToken());
  const [activeTab, setActiveTab] = useState('dashboard');
  const [toasts, setToasts] = useState([]);
  const [opStatus, setOpStatus] = useState('free');
  const [activeCallIds, setActiveCallIds] = useState(() => new Set());
  const [refreshKey, setRefreshKey] = useState(0);
  const [restoring, setRestoring] = useState(true);
  const [menuOpen, setMenuOpen] = useState(false);
  const [campaignCreateRequest,setCampaignCreateRequest] = useState(0);
  const isAdmin = user?.role === 'admin';
  const clearWorkspace = useCallback(() => {
    setActiveCallIds(new Set());
    setOpStatus('');
    setToasts([]);
    setMenuOpen(false);
    setCampaignCreateRequest(0);
    setActiveTab('dashboard');
  }, []);

  // Never carry an administrator-only page into an operator session. This can
  // happen when an admin logs out while Settings is open and another user logs
  // in without a full page reload.
  useEffect(() => {
    if (user?.role !== 'admin' && ADMIN_TABS.has(activeTab)) {
      setActiveTab('dashboard');
    }
  }, [user, activeTab]);

  useEffect(() => {
    let active = true;
    api('/auth/me').then((res) => {
      if (!active) return;
      if (res?.ok) {
        const restored = { id: res.user_id, login: res.login, role: res.role, tenant_id: res.tenant_id };
        setSession(true, restored);
        setUser(restored);
        setToken(getToken());
      }
      setRestoring(false);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const handleUnauthorized = () => {
      clearWorkspace();
      setUser(null);
      setToken('');
    };
    window.addEventListener('ats_unauthorized', handleUnauthorized);
    return () => window.removeEventListener('ats_unauthorized', handleUnauthorized);
  }, [clearWorkspace]);

  // Repair sessions created by older builds that stored only the role.
  useEffect(() => {
    if (!token || !user || (user.login && user.id != null)) return undefined;
    let active = true;
    api('/auth/me').then((res) => {
      if (!active || !res?.ok) return;
      const restored = { id: res.user_id, login: res.login, role: res.role };
      setSession(token, restored);
      setUser(restored);
    });
    return () => { active = false; };
  }, [token, user]);

  const addToast = useCallback((msg, type = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, msg, type }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4000);
  }, []);

  const removeToast = useCallback((id) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const refreshVisibleData = useCallback(() => {
    setRefreshKey((previous) => previous + 1);
  }, []);
  const notifyLiveChange = useLiveUpdates(!!token, activeTab, refreshVisibleData);

  // Reconcile read-only operational pages when workers publish changes.
  // The backend currently sends a generic 'campaign' invalidation event.
  // Track call IDs separately so call phase changes do not inflate the counter.
  const handleSSEEvent = useCallback((evType, data) => {
    notifyLiveChange();
    if (evType !== 'call') return;
    const callId = data?.id ?? data?.call_id;
    if (callId === undefined || callId === null) return;

    const terminalStatuses = new Set([
      'done', 'failed', 'busy', 'no_answer', 'machine', 'blocked',
      'canceled', 'cancelled', 'timeout', 'no_operator', 'exhausted', 'missed',
    ]);
    const key = String(callId);
    setActiveCallIds((previous) => {
      const next = new Set(previous);
      if (terminalStatuses.has(data?.status)) next.delete(key);
      else next.add(key);
      return next;
    });
  }, [notifyLiveChange]);

  useSSE(handleSSEEvent, !!token);

  // Seed the counter from the database so calls already in progress are not
  // invisible until their next SSE event arrives.
  useEffect(() => {
    if (!token) return undefined;
    let active = true;
    api('/dashboard').then((res) => {
      if (!active || !Array.isArray(res?.active_calls)) return;
      const ids = res.active_calls
        .map((call) => call?.id ?? call?.call_id)
        .filter((id) => id !== undefined && id !== null)
        .map(String);
      setActiveCallIds(new Set(ids));
    });
    return () => { active = false; };
  }, [token, refreshKey]);

  // Load the persisted operator status and write status changes to the API.
  useEffect(() => {
    let active = true;
    if (user?.role !== 'operator') return () => { active = false; };

    api('/operators').then((res) => {
      if (!active || !Array.isArray(res?.operators)) return;
      const mine = res.operators.find((op) => String(op.user_id) === String(user.id));
      if (mine?.status) setOpStatus(mine.status);
    });
    return () => { active = false; };
  }, [user, refreshKey]);

  const handleOperatorStatus = useCallback(async (status) => {
    const res = await api('/operators/status', { body: { status } });
    if (res?.ok) {
      setOpStatus(status);
      addToast(status === 'free' ? 'Статус: свободен' : 'Статус: перерыв', 'ok');
    } else {
      addToast(`Не удалось изменить статус: ${res?.error || '?'}`, 'err');
    }
  }, [addToast]);

  const handleLogout = async () => {
    const result = await api('/auth/logout', { method: 'POST', body: {} });
    if (!result?.ok) {
      addToast('Не удалось завершить сессию. Повторите попытку.', 'err');
      return;
    }
    setSession('', null);
    clearWorkspace();
    setUser(null);
    setToken('');
  };

  const handleLoginSuccess = (usr) => {
    clearWorkspace();
    setUser(usr);
    setToken(getToken());
  };

  if (restoring) {
    return <div className="fixed inset-0 flex items-center justify-center bg-[#070d17] text-muted">Загрузка рабочего пространства...</div>;
  }

  if (!token || !user) {
    return <AuthGate onLoginSuccess={handleLoginSuccess} />;
  }

  const renderTabContent = () => {
    switch (activeTab) {
      case 'dashboard':
        return <Dashboard onNavigate={setActiveTab} refreshKey={refreshKey} isAdmin={isAdmin} onCreateCampaign={() => {setActiveTab('campaigns');setCampaignCreateRequest(value => value+1);}} />;
      case 'campaigns':
        return <Campaigns addToast={addToast} refreshKey={refreshKey} isAdmin={isAdmin} createRequest={campaignCreateRequest} onCreateRequestHandled={() => setCampaignCreateRequest(0)} />;
      case 'journal':
        return <Journal addToast={addToast} refreshKey={refreshKey} isAdmin={isAdmin} />;
      case 'numbers':
        return <NumberPool addToast={addToast} refreshKey={refreshKey} isAdmin={isAdmin} />;
      case 'acd':
        return <Operators addToast={addToast} refreshKey={refreshKey} isAdmin={user?.role === 'admin'} />;
      case 'reports':
        return <Reports addToast={addToast} refreshKey={refreshKey} />;
      case 'settings':
        return <Settings addToast={addToast} refreshKey={refreshKey} />;
      default:
        return <Dashboard onNavigate={setActiveTab} refreshKey={refreshKey} />;
    }
  };

  return (
    <div className="rats-shell">
      <Sidebar
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        user={user}
        onLogout={handleLogout}
        menuOpen={menuOpen}
        onCloseMenu={() => setMenuOpen(false)}
      />

      <div className="work">
        <Topbar
          user={user}
          opStatus={opStatus}
          onStatusChange={handleOperatorStatus}
          activeCallsCount={activeCallIds.size}
          activeTab={activeTab}
          onOpenMenu={() => setMenuOpen(true)}
        />

        <main className="workspace-main">
          <div className="tools"><span>{isAdmin ? 'Рабочее пространство' : 'Моё рабочее пространство'}</span><button type="button" onClick={() => {invalidateApiCache();refreshVisibleData();}}>Обновить данные</button></div>
          <section className="rats-content">{renderTabContent()}</section>
        </main>
      </div>

      <ToastContainer toasts={toasts} removeToast={removeToast} />
    </div>
  );
}
