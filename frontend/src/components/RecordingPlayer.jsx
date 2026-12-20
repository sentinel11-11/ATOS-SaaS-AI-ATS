import React, { useEffect, useId, useRef, useState } from 'react';
import { ChevronDown, ChevronUp, Download, Pause, Play, Volume2, VolumeX } from 'lucide-react';

const clock = (value) => {
  const seconds = Number.isFinite(value) ? Math.max(0, Math.floor(value)) : 0;
  return `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
};

export default function RecordingPlayer({ source, durationHint=0 }) {
  const safeSource = typeof source === 'string' && /^\/api\/v2\/recordings\/[0-9a-f-]{36}$/i.test(source) ? source : '';
  if (!safeSource) return <span className="text-[11px] text-dim">Нет прикреплённой записи</span>;
  return <RecordingControls key={safeSource} safeSource={safeSource} durationHint={durationHint} />;
}

function RecordingControls({ safeSource, durationHint }) {
  const [opened, setOpened] = useState(false);
  const [collapsed, setCollapsed] = useState(true);
  const [failed, setFailed] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(1);
  const audio = useRef(null);
  const controlsId = useId();

  useEffect(() => {
    const element = audio.current;
    return () => { if (element) {element.pause();element.removeAttribute('src');element.load();} };
  }, [opened, safeSource]);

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

  return <div className="rats-recording">
    {opened&&<audio ref={audio} data-call-recording autoPlay preload="metadata" src={safeSource} onPlay={play} hidden
      onPause={()=>setPlaying(false)} onEnded={()=>setPlaying(false)} onLoadedMetadata={metadata} onDurationChange={metadata}
      onTimeUpdate={event=>setPosition(event.currentTarget.currentTime)} onError={()=>{setFailed(true);setPlaying(false);}} aria-label="Запись разговора"/>}
    <div className="rats-player">
      <button type="button" aria-label={!opened?'Прослушать':playing?'Пауза':'Воспроизвести'} onClick={()=>{if(!opened)setOpened(true);else toggle();}}>{playing?<Pause size={13}/>:<Play size={13}/>}</button>
      <time aria-label="Время записи">{clock(position)} / {clock(duration||durationHint)}</time>
      <input type="range" min="0" max={duration||1} step="0.1" value={Math.min(position,duration||0)} disabled={!duration} aria-label="Перемотка записи" aria-valuetext={`${clock(position)} из ${clock(duration||durationHint)}`} onChange={seek}/>
      <a href={`${safeSource}?download=true`} aria-label="Скачать запись" title="Скачать запись"><Download size={17}/></a>
    </div>
    {opened&&<button type="button" className="recording-options-toggle" aria-label={collapsed?'Развернуть плеер':'Свернуть плеер'} aria-expanded={!collapsed} aria-controls={controlsId} onClick={()=>setCollapsed(value=>!value)}>{collapsed?<ChevronDown size={12}/>:<ChevronUp size={12}/>}Звук</button>}
    {opened&&<div id={controlsId} hidden={collapsed} className="recording-options">
      <button type="button" aria-label={volume?'Выключить звук записи':'Включить звук записи'} onClick={()=>{const next=volume?0:1;setVolume(next);if(audio.current)audio.current.volume=next;}}>{volume?<Volume2 size={16}/>:<VolumeX size={16}/>}</button>
      <input type="range" min="0" max="1" step="0.05" value={volume} aria-label="Громкость записи" onChange={event=>{const next=Number(event.target.value);setVolume(next);if(audio.current)audio.current.volume=next;}}/>
    </div>}
    {failed&&<span role="alert" className="bad recording-error">Не удалось загрузить запись. Проверьте доступ и наличие файла на сервере.</span>}
  </div>;
}
