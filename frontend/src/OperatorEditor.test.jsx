import React from 'react';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import Settings from './pages/Settings';
import AmdSettings from './components/AmdSettings';
import {api} from './api';

vi.mock('./api', () => ({api: vi.fn(), waitForJob: vi.fn(async result => result)}));
vi.mock('./components/AmdSettings', () => ({default: vi.fn(() => <div />)}));
afterEach(cleanup);

const existing = {id: 'existing-operator', login: 'operator1', op_name: 'Первый оператор',
  name: 'Первый оператор', ext: '101', role: 'operator', active: true, megafon_user: 'old-vats-user'};
let users;
let save;

beforeEach(() => {
  users = [existing];
  save = async () => ({ok: true});
  api.mockImplementation(async (path, options) => {
    if (path === '/users/save') return save(options.body);
    if (path === '/users') return {ok: true, users};
    if (path === '/settings/raw') return {ok: true, provider_config: {amocrm: {}, ami: {host: '127.0.0.1'}}};
    if (path === '/settings') return {ok: true, settings: {provider: 'multicom_ami'}};
    if (path === '/amocrm/users') return {ok: true, users: []};
    if (path === '/api/v1/workspace/amo/pipelines') return {ok: true, pipelines: []};
    return {ok: true};
  });
});

async function openNew() {
  const addToast = vi.fn();
  render(<Settings addToast={addToast} />);
  await userEvent.click(await screen.findByRole('button', {name: 'Новый пользователь / оператор'}));
  return addToast;
}

it('keeps the populated settings page out of operator keystroke renders and requests', async () => {
  await openNew();
  const backgroundRenders = AmdSettings.mock.calls.length;
  const requests = api.mock.calls.length;
  await userEvent.type(screen.getByPlaceholderText('operator2'), 'techoper');
  await userEvent.type(screen.getByPlaceholderText('Иван Оператор'), 'Михаил Оператор');
  await userEvent.type(screen.getByPlaceholderText('101'), '888');
  const password = document.querySelectorAll('input[type="password"]');
  await userEvent.type(password[password.length - 1], 'SyntheticPass.123');
  expect(screen.getByPlaceholderText('operator2').value).toBe('techoper');
  expect(AmdSettings.mock.calls.length).toBe(backgroundRenders);
  expect(api.mock.calls.length).toBe(requests);
});

it('submits once while saving, refreshes the operator list and preserves unrelated settings', async () => {
  const addToast = await openNew();
  const host = screen.getByDisplayValue('127.0.0.1');
  fireEvent.change(host, {target: {value: 'localhost'}});
  await userEvent.type(screen.getByLabelText('Логин (для входа)'), 'techoper');
  await userEvent.type(screen.getByLabelText('Имя оператора'), 'Misha');
  await userEvent.type(screen.getByLabelText('Внутренний номер'), '888');
  await userEvent.type(screen.getByLabelText('Пароль (мин. 12 символов)'), 'SyntheticPass.123');
  let release;
  save = vi.fn(() => new Promise(resolve => { release = resolve; }));
  await userEvent.click(screen.getByRole('button', {name: 'Сохранить пользователя'}));
  const pending = screen.getByRole('button', {name: 'Сохранение…'});
  expect(pending.disabled).toBe(true);
  fireEvent.submit(pending.closest('form'));
  expect(save).toHaveBeenCalledTimes(1);
  expect(save).toHaveBeenCalledWith({id: 0, login: 'techoper', name: 'Misha', ext: '888',
    role: 'operator', password: 'SyntheticPass.123', active: true, megafon_user: ''});
  users = [...users, {id: 'new-operator', login: 'techoper', role: 'operator', active: true, ext: '888'}];
  release({ok: true});
  await screen.findByText('@techoper');
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(addToast).toHaveBeenCalledWith('Пользователь сохранён', 'ok');
  expect(host.value).toBe('localhost');
});

it('keeps the draft on a save error and permits retry', async () => {
  await openNew();
  await userEvent.type(screen.getByLabelText('Логин (для входа)'), 'techoper');
  await userEvent.type(screen.getByLabelText('Пароль (мин. 12 символов)'), 'SyntheticPass.123');
  save = vi.fn().mockResolvedValueOnce({ok: false, error: 'conflict', detail: 'Логин уже занят.'})
    .mockResolvedValueOnce({ok: true});
  await userEvent.click(screen.getByRole('button', {name: 'Сохранить пользователя'}));
  expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveProperty('textContent', 'Логин уже занят.');
  expect(screen.getByLabelText('Логин (для входа)').value).toBe('techoper');
  await userEvent.click(screen.getByRole('button', {name: 'Сохранить пользователя'}));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(save).toHaveBeenCalledTimes(2);
});

it('edits an existing operator without a password, can clear the name and resets drafts between openings', async () => {
  render(<Settings addToast={vi.fn()} />);
  await screen.findByText('@operator1');
  await userEvent.click(screen.getByTitle('Редактировать'));
  const dialog = screen.getByRole('dialog');
  expect(within(dialog).getByLabelText('Пароль (оставить пустым — не менять)').value).toBe('');
  await userEvent.clear(within(dialog).getByLabelText('Имя оператора'));
  save = vi.fn(async () => ({ok: true}));
  await userEvent.click(within(dialog).getByRole('button', {name: 'Сохранить пользователя'}));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(save).toHaveBeenCalledWith(expect.objectContaining({id: existing.id, name: '', password: '',
    megafon_user: 'old-vats-user'}));
  await userEvent.click(screen.getByRole('button', {name: 'Новый пользователь / оператор'}));
  expect(screen.getByLabelText('Имя оператора').value).toBe('');
  expect(screen.getByLabelText('Логин (для входа)').value).toBe('');
  await userEvent.click(screen.getByRole('button', {name: 'Отмена', exact: true}));
  await userEvent.click(screen.getByTitle('Редактировать'));
  expect(screen.getByLabelText('Имя оператора').value).toBe('Первый оператор');
});

it('validates new operator credentials before sending a request', async () => {
  await openNew();
  await userEvent.type(screen.getByLabelText('Логин (для входа)'), 'techoper');
  await userEvent.type(screen.getByLabelText('Пароль (мин. 12 символов)'), 'short');
  await userEvent.click(screen.getByRole('button', {name: 'Сохранить пользователя'}));
  expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveProperty('textContent', 'Пароль пользователя — минимум 12 символов');
  expect(api.mock.calls.filter(([path]) => path === '/users/save')).toHaveLength(0);
});
