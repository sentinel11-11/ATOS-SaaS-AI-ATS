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
  expect(audio.controls).toBe(false);
  expect(screen.getByRole('slider',{name:'Перемотка записи'})).toBeTruthy();
  expect(audio.getAttribute('src')).toBe(source);
  expect(screen.getByRole('link',{name:'Скачать запись'}).getAttribute('href')).toBe(source+'?download=true');
  fireEvent.error(audio);
  expect(screen.getByRole('alert').textContent).toContain('Не удалось загрузить запись');
});

it('seeks with a visible timeline when paused or playing and updates time and volume',async()=>{
  render(<RecordingPlayer source={source} />);
  fireEvent.click(screen.getByRole('button',{name:'Прослушать'}));
  const audio=screen.getByLabelText('Запись разговора');
  Object.defineProperty(audio,'duration',{configurable:true,value:32});
  fireEvent.loadedMetadata(audio);
  const timeline=screen.getByRole('slider',{name:'Перемотка записи'});
  expect(timeline.disabled).toBe(false);
  fireEvent.change(timeline,{target:{value:'20.5'}});
  expect(audio.currentTime).toBe(20.5);
  expect(screen.getByLabelText('Время записи').textContent).toBe('00:20 / 00:32');
  fireEvent.play(audio);
  expect(screen.getByRole('button',{name:'Пауза'})).toBeTruthy();
  fireEvent.change(timeline,{target:{value:'5.5'}});
  expect(audio.currentTime).toBe(5.5);
  fireEvent.pause(audio);
  expect(screen.getByRole('button',{name:'Воспроизвести'})).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'Развернуть плеер'}));
  fireEvent.change(screen.getByRole('slider',{name:'Громкость записи'}),{target:{value:'0.3'}});
  expect(audio.volume).toBe(0.3);
  fireEvent.click(screen.getByRole('button',{name:'Выключить звук записи'}));
  expect(audio.volume).toBe(0);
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

it('preserves audio on a refresh and unloads it before showing a different recording',()=>{
  const view=render(<RecordingPlayer source={source} />);
  fireEvent.click(screen.getByRole('button',{name:'Прослушать'}));
  const first=screen.getByLabelText('Запись разговора');first.pause=vi.fn();
  view.rerender(<RecordingPlayer source={source} durationHint={12} />);
  expect(screen.getByLabelText('Запись разговора')).toBe(first);
  expect(first.pause).not.toHaveBeenCalled();
  view.rerender(<RecordingPlayer source={source.replace('11111111','22222222')} />);
  expect(first.pause).toHaveBeenCalledOnce();
  expect(first.getAttribute('src')).toBeNull();
  expect(document.querySelector('audio')).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Прослушать'}));
  expect(screen.getByLabelText('Запись разговора').getAttribute('src')).toBe(source.replace('11111111','22222222'));
});

it('collapses without unloading or pausing audio and restores the current position and volume',()=>{
  render(<RecordingPlayer source={source} />);
  fireEvent.click(screen.getByRole('button',{name:'Прослушать'}));
  const audio=screen.getByLabelText('Запись разговора');
  Object.defineProperty(audio,'duration',{configurable:true,value:32});
  fireEvent.loadedMetadata(audio);
  fireEvent.play(audio);
  audio.currentTime=12.5;fireEvent.timeUpdate(audio);
  fireEvent.click(screen.getByRole('button',{name:'Развернуть плеер'}));
  fireEvent.change(screen.getByRole('slider',{name:'Громкость записи'}),{target:{value:'0.3'}});
  fireEvent.click(screen.getByRole('button',{name:'Свернуть плеер'}));
  expect(screen.getByRole('slider',{name:'Перемотка записи'}).value).toBe('12.5');
  expect(screen.queryByRole('slider',{name:'Громкость записи'})).toBeNull();
  expect(screen.getByRole('button',{name:'Пауза'})).toBeTruthy();
  expect(screen.getByLabelText('Запись разговора')).toBe(audio);
  expect(audio.pause).not.toHaveBeenCalled();expect(audio.load).not.toHaveBeenCalled();
  audio.currentTime=14;fireEvent.timeUpdate(audio);
  expect(screen.getByLabelText('Время записи').textContent).toBe('00:14 / 00:32');
  fireEvent.click(screen.getByRole('button',{name:'Развернуть плеер'}));
  expect(screen.getByRole('slider',{name:'Перемотка записи'}).value).toBe('14');
  expect(screen.getByRole('slider',{name:'Громкость записи'}).value).toBe('0.3');
  expect(audio.volume).toBe(0.3);expect(audio.getAttribute('src')).toBe(source);
});

it('shows missing recordings explicitly and never loads an external recording URL',()=>{
  render(<RecordingPlayer source="https://outside.example/recording.wav" />);
  expect(screen.getByText('Нет прикреплённой записи')).toBeTruthy();
  expect(document.querySelector('audio,a')).toBeNull();
});
