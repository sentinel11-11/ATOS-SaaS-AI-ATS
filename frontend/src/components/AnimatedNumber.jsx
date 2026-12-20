import React, { useEffect, useRef, useState } from 'react';

export default function AnimatedNumber({ value, suffix='', decimals=0 }) {
  const [display,setDisplay]=useState(0),last=useRef(0);
  useEffect(()=>{
    if(!Number.isFinite(value))return;
    if(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches){last.current=value;setDisplay(value);return;}
    const from=last.current;let frame,start;
    const update=now=>{start??=now;const progress=Math.min(1,(now-start)/950);const next=from+(value-from)*(1-(1-progress)**2);last.current=next;setDisplay(next);if(progress<1)frame=requestAnimationFrame(update);};
    frame=requestAnimationFrame(update);return()=>cancelAnimationFrame(frame);
  },[value]);
  return <>{Number.isFinite(value)?new Intl.NumberFormat('ru-RU',{maximumFractionDigits:decimals}).format(decimals?display:Math.round(display)):'—'}{Number.isFinite(value)&&suffix}</>;
}
