import React from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import RetentionSettings from './components/RetentionSettings';
import { api } from './api';

vi.mock('./api', () => ({ api: vi.fn() }));
const endpoint = '/api/v1/workspace/settings/retention';
const defaults = { contacts_days: 0, recordings_days: 0, call_history_days: 0, service_data_days: 0, callback_affinity_days: 7 };
const response = (extra = {}) => ({ ok: true, settings: {...defaults}, last_run_at: null, last_result: {}, pending_file_deletions: 0, failed_file_deletions: 0, ...extra });
beforeEach(() => api.mockReset());
afterEach(cleanup);

it('shows existing defaults and saves independent storage periods as numbers', async () => {
  api.mockImplementation(async (_path, options) => response(options?.body ? {settings: options.body} : {}));
  const addToast = vi.fn();
  render(<RetentionSettings addToast={addToast} />);
  const audio = await screen.findByRole('spinbutton', {name: /Аудиозаписи, дней/});
  const callback = screen.getByRole('spinbutton', {name: /Привязка для обратного звонка, дней/});
  expect(audio.value).toBe('0');
  expect(callback.value).toBe('7');
  fireEvent.change(audio, {target: {value: '90'}});
  fireEvent.change(callback, {target: {value: '14'}});
  fireEvent.click(screen.getByRole('button', {name: 'Сохранить сроки хранения'}));
  await waitFor(() => expect(api).toHaveBeenCalledWith(endpoint, {method: 'PUT', body: {...defaults, recordings_days: 90, callback_affinity_days: 14}}));
  await waitFor(() => expect(addToast).toHaveBeenCalledWith('Сроки хранения сохранены', 'ok'));
});

it('keeps unsaved input when refreshing cleanup status and shows file deletion errors', async () => {
  api.mockResolvedValueOnce(response()).mockResolvedValueOnce(response({
    last_run_at: '2026-12-02T10:00:00Z', last_result: {contacts: 4, calls: 10},
    pending_file_deletions: 3, failed_file_deletions: 2,
  }));
  render(<RetentionSettings />);
  const contacts = await screen.findByRole('spinbutton', {name: /Базы контактов, дней/});
  fireEvent.change(contacts, {target: {value: '180'}});
  fireEvent.click(screen.getByRole('button', {name: 'Обновить результат'}));
  expect(await screen.findByText(/Не удалось удалить файлов: 2/)).toBeTruthy();
  expect(contacts.value).toBe('180');
  expect(screen.getByText(/контактов — 4.*звонков — 10/)).toBeTruthy();
  expect(api.mock.calls.every(([, options]) => options?.method !== 'PUT')).toBe(true);
});

it('preserves the form and does not report success when the server rejects a save', async () => {
  api.mockResolvedValueOnce(response()).mockResolvedValueOnce({ok: false, error: 'network_unavailable'});
  const addToast = vi.fn();
  render(<RetentionSettings addToast={addToast} />);
  const history = await screen.findByRole('spinbutton', {name: /Журнал звонков, дней/});
  fireEvent.change(history, {target: {value: '365'}});
  fireEvent.click(screen.getByRole('button', {name: 'Сохранить сроки хранения'}));
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect(history.value).toBe('365');
  expect(addToast).not.toHaveBeenCalled();
  expect(screen.getByRole('button', {name: 'Сохранить сроки хранения'}).disabled).toBe(false);
});

it('rejects a zero callback period and fractional storage days before making a write', async () => {
  api.mockResolvedValue(response());
  render(<RetentionSettings />);
  const callback = await screen.findByRole('spinbutton', {name: /Привязка для обратного звонка, дней/});
  fireEvent.change(callback, {target: {value: '0'}});
  fireEvent.submit(callback.closest('form'));
  expect(screen.getByRole('alert').textContent).toContain('от 1 до 3650');
  fireEvent.change(callback, {target: {value: '7'}});
  const audio = screen.getByRole('spinbutton', {name: /Аудиозаписи, дней/});
  fireEvent.change(audio, {target: {value: '1.5'}});
  fireEvent.submit(audio.closest('form'));
  expect(api).toHaveBeenCalledTimes(1);
});
