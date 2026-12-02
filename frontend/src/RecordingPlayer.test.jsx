import React from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import RecordingPlayer from './components/RecordingPlayer';

const source='/api/v2/recordings/11111111-1111-4111-8111-111111111111';
beforeEach(()=>{
  vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{});
  vi.spyOn(HTMLMediaElement.prototype,'load').mockImplementation(()=>{});
});
afterEach(()=>{cleanup();vi.restoreAllMocks();});

it('opens an authenticated inline player and offers a download without public tokens',()=>{
  render(<RecordingPlayer source={source} />);
  expect(document.querySelector('audio')).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Прослушать'}));
  const audio=screen.getByLabelText('Запись разговора');
  expect(audio.controls).toBe(true);
  expect(audio.getAttribute('src')).toBe(source);
  expect(screen.getByRole('link',{name:'Скачать запись'}).getAttribute('href')).toBe(source+'?download=true');
  fireEvent.error(audio);
  expect(screen.getByRole('alert').textContent).toContain('Не удалось загрузить запись');
});

it('pauses another recording while leaving an active browser phone audio alone',()=>{
  render(<><audio aria-label="Разговор WebRTC" /><RecordingPlayer source={source} /><RecordingPlayer source={source.replace('11111111','22222222')} /></>);
  screen.getAllByRole('button',{name:'Прослушать'}).forEach(button=>fireEvent.click(button));
  const [first,second]=screen.getAllByLabelText('Запись разговора');
  first.pause=vi.fn();
  const remote=screen.getByLabelText('Разговор WebRTC');remote.pause=vi.fn();
  fireEvent.play(second);
  expect(first.pause).toHaveBeenCalledOnce();
  expect(remote.pause).not.toHaveBeenCalled();
});

it('stops loading and playing a recording when the journal page changes',()=>{
  const view=render(<RecordingPlayer source={source} />);
  fireEvent.click(screen.getByRole('button',{name:'Прослушать'}));
  const audio=screen.getByLabelText('Запись разговора');audio.pause=vi.fn();
  view.unmount();
  expect(audio.pause).toHaveBeenCalledOnce();
  expect(audio.getAttribute('src')).toBeNull();
});

it('shows missing recordings explicitly and never loads an external recording URL',()=>{
  render(<RecordingPlayer source="https://outside.example/recording.wav" />);
  expect(screen.getByText('Нет прикреплённой записи')).toBeTruthy();
  expect(document.querySelector('audio,a')).toBeNull();
});
