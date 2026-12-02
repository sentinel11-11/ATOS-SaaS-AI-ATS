import React, { useEffect, useRef, useState } from 'react';

export default function RecordingPlayer({ source }) {
  const [opened, setOpened] = useState(false);
  const [failed, setFailed] = useState(false);
  const audio = useRef(null);
  const safeSource = typeof source === 'string' && /^\/api\/v2\/recordings\/[0-9a-f-]{36}$/i.test(source) ? source : '';

  useEffect(() => {
    const element = audio.current;
    return () => { if (element) {element.pause();element.removeAttribute('src');element.load();} };
  }, [opened, safeSource]);

  useEffect(() => {setOpened(false);setFailed(false);}, [safeSource]);
  const play = (event) => {
    document.querySelectorAll('audio[data-call-recording]').forEach((element) => {
      if (element !== event.currentTarget) element.pause();
    });
  };

  if (!safeSource) return <span className="text-[11px] text-dim">Нет прикреплённой записи</span>;
  return <div className="flex flex-col gap-2 min-w-[220px]">
    {!opened && <button type="button" onClick={() => setOpened(true)} className="px-2 py-1 rounded-lg bg-acc/20 text-acc2 text-xs self-start">Прослушать</button>}
    {opened && <audio ref={audio} data-call-recording controls autoPlay preload="none" src={safeSource} onPlay={play} onError={() => setFailed(true)} className="h-9 w-[240px] max-w-full" aria-label="Запись разговора" />}
    {failed && <span role="alert" className="text-bad text-[11px]">Не удалось загрузить запись. Проверьте доступ и наличие файла на сервере.</span>}
    <a href={`${safeSource}?download=true`} className="text-[11px] text-muted underline self-start">Скачать запись</a>
  </div>;
}
