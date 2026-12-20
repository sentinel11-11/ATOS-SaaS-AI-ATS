import React, { useRef, useState } from 'react';
import { Lock, User, ArrowRight, Eye, EyeOff, CircleHelp, Pause, Play } from 'lucide-react';
import { api, setSession } from '../api';
import logo from '../assets/rats-logo.svg?no-inline';
import scene from '../assets/login-scene.html?raw';

export default function AuthGate({ onLoginSuccess }) {
  const [login, setLogin] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [visible, setVisible] = useState(false);
  const [paused, setPaused] = useState(false);
  const help = useRef(null);
  const handleSubmit = async (e) => {
    e.preventDefault();
    const normalizedLogin = login.trim();
    if (!normalizedLogin || !password) return setError('Заполните логин и пароль');
    setError('');
    setLoading(true);

    const res = await api('/auth/login', {
      body: { login: normalizedLogin, password },
    });

    setLoading(false);
    if (res && res.ok) {
      const user = { id: res.user_id, login: res.login, role: res.role, tenant_id: res.tenant_id };
      setSession(true, user);
      if (onLoginSuccess) onLoginSuccess(user);
    } else {
      if (res?.error === 'tenant_required' || res?.error === 'workspace_required') {
        setError('Рабочее пространство не настроено. Обратитесь к администратору.');
        return;
      }
      setError(
        ['rate_limit', 'too_many_attempts', 'login_rate_limited'].includes(res?.error)
          ? `Слишком много попыток входа${res?.retry_after_sec ? `, повторите через ${res.retry_after_sec} с` : ''}`
          : 'Неверный логин или пароль'
      );
    }
  };

  return <div className="rats-login">
    <div className={`rats-login-scene${paused ? ' still' : ''}`} aria-hidden="true" dangerouslySetInnerHTML={{ __html: scene }} />
    <header><div className="brand"><img src={logo} alt="" />RATS <span>ATS</span></div><button className="help" type="button" onClick={() => help.current.showModal()}><CircleHelp size={16} />Помощь</button></header>
    <main><section className="panel" aria-labelledby="rats-title">
      <div className="seal"><Lock size={24} /></div><h1 id="rats-title">Войти в аккаунт</h1><p>Добро пожаловать в RATS ATS</p>
      <form onSubmit={handleSubmit}>
        <label htmlFor="login">Логин</label><div className="field"><User size={19} /><input id="login" name="login" autoComplete="username" value={login} onChange={event => setLogin(event.target.value)} placeholder="Введите логин" /></div>
        <label htmlFor="password">Пароль</label><div className="field"><Lock size={19} /><input id="password" name="password" type={visible ? 'text' : 'password'} autoComplete="current-password" value={password} onChange={event => setPassword(event.target.value)} placeholder="Введите пароль" /><button type="button" aria-label={visible ? 'Скрыть пароль' : 'Показать пароль'} onClick={() => setVisible(value => !value)}>{visible ? <EyeOff size={19} /> : <Eye size={19} />}</button></div>
        {error && <p role="alert">{error}</p>}
        <button className="submit" type="submit" disabled={loading}>{loading ? 'Проверка...' : 'Войти в систему'}<ArrowRight size={19} /></button>
      </form>
      <div className="hint">Нет доступа? <button type="button" onClick={() => help.current.showModal()}>Как получить доступ</button></div>
    </section></main>
    <footer><span>© RATS ATS</span><button type="button" onClick={() => setPaused(value => !value)}>{paused ? <Play size={14} /> : <Pause size={14} />}{paused ? 'Включить анимацию' : 'Остановить анимацию'}</button></footer>
    <dialog ref={help} aria-labelledby="help-title"><strong id="help-title">Помощь со входом</strong><p>Логин и пароль выдаёт администратор вашей АТС. Если вы забыли пароль или у вас ещё нет аккаунта, обратитесь к администратору.</p><button className="help" onClick={() => help.current.close()}>Понятно</button></dialog>
  </div>;
}
