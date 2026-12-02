import React, { useEffect, useId, useRef, useState } from 'react';
import { ChevronDown, ChevronUp, Pause, Play, Volume2, VolumeX } from 'lucide-react';

const clock = (value) => {
  const seconds = Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0;
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
};

export default function RecordingPlayer({ source }) {
  const [opened, setOpened] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [failed, setFailed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(1);
  const audio = useRef(null);
  const controlsId = useId();
  const safeSource = typeof source === 'string' && /^\/api\/v2\/recordings\/[0-9a-f-]{36}$/i.test(source) ? source : '';

  useEffect(() => {
    const element = audio.current;
    return () => { if (element) {element.pause();element.removeAttribute('src');element.load();} };
  }, [opened, safeSource]);

  useEffect(() => {setOpened(false);setCollapsed(false);setFailed(false);setPlaying(false);setPosition(0);setDuration(0);setVolume(1);}, [safeSource]);
  const play = (event) => {
    setPlaying(true);
    document.querySelectorAll('audio[data-call-recording]').forEach((element) => {
      if (element !== event.currentTarget) element.pause();
    });
  };
  const toggle = async () => {
    if (!audio.current) return;
    if (!audio.current.paused) { audio.current.pause(); return; }
    try { setFailed(false); await audio.current.play(); }
    catch { setFailed(true); }
  };
  const seek = (event) => {
    const value = Number(event.target.value);
    if (!audio.current || !Number.isFinite(duration) || duration <= 0) return;
    audio.current.currentTime = Math.min(duration, Math.max(0, value));
    setPosition(audio.current.currentTime);
  };
  const metadata = (event) => {
    const value = event.currentTarget.duration;
    setDuration(Number.isFinite(value) ? value : 0);
  };

  if (!safeSource) return <span className="text-[11px] text-dim">Нет прикреплённой записи</span>;
  return <div className={`flex min-w-0 flex-col gap-2 py-2 ${opened ? 'w-full max-w-[280px]' : 'max-w-full items-start'}`}>
    {!opened && <button type="button" onClick={() => setOpened(true)} className="px-2 py-1 rounded-lg bg-acc/20 text-acc2 text-xs self-start">Прослушать</button>}
    {opened && <div className="rounded-xl bg-[#0b1728] border border-line p-2.5 space-y-2">
      <audio ref={audio} data-call-recording autoPlay preload="metadata" src={safeSource} onPlay={play} hidden
        onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)} onLoadedMetadata={metadata} onDurationChange={metadata}
        onTimeUpdate={(event) => setPosition(event.currentTarget.currentTime)} onError={() => {setFailed(true);setPlaying(false);}}
        aria-label="Запись разговора" />
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" onClick={toggle} aria-label={playing ? 'Пауза' : 'Воспроизвести'} className="rounded-full shrink-0 p-2 bg-acc/20 text-acc2 hover:bg-acc/40">
          {playing ? <Pause className="w-4 h-4" /> : <Play className="w-4 h-4" />}
        </button>
        <span className="text-[11px] text-white tabular-nums whitespace-nowrap" aria-label="Время записи">{clock(position)} / {clock(duration)}</span>
        <button type="button" aria-label={collapsed ? 'Развернуть плеер' : 'Свернуть плеер'} aria-expanded={!collapsed} aria-controls={controlsId}
          onClick={() => setCollapsed((value) => !value)} className="flex shrink-0 items-center gap-1 text-[10px] text-muted hover:text-white ml-auto py-1">
          {collapsed ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />}{collapsed ? 'Развернуть' : 'Свернуть'}
        </button>
      </div>
      <div id={controlsId} hidden={collapsed} className={collapsed ? 'hidden' : 'space-y-2'}>
        <input type="range" min="0" max={duration || 1} step="0.1" value={Math.min(position, duration || 0)} disabled={!duration}
          aria-label="Перемотка записи" aria-valuetext={`${clock(position)} из ${clock(duration)}`} onChange={seek}
          className="block w-full h-5 cursor-pointer accent-[#60a5fa] disabled:opacity-40" />
        <div className="flex items-center gap-2">
          <button type="button" aria-label={volume ? 'Выключить звук записи' : 'Включить звук записи'} onClick={() => {const next = volume ? 0 : 1;setVolume(next);if(audio.current)audio.current.volume=next;}} className="text-muted p-1">
            {volume ? <Volume2 className="w-4 h-4" /> : <VolumeX className="w-4 h-4" />}
          </button>
          <input type="range" min="0" max="1" step="0.05" value={volume} aria-label="Громкость записи" onChange={(event) => {const next=Number(event.target.value);setVolume(next);if(audio.current)audio.current.volume=next;}} className="w-full min-w-0 accent-[#60a5fa]" />
        </div>
      </div>
    </div>}
    {failed && <span role="alert" className="text-bad text-[11px]">Не удалось загрузить запись. Проверьте доступ и наличие файла на сервере.</span>}
    <a href={`${safeSource}?download=true`} className="text-[11px] text-muted underline self-start">Скачать запись</a>
  </div>;
}
