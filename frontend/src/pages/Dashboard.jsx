import React, { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import AnimatedNumber from '../components/AnimatedNumber';
import AnswerBadge from '../components/AnswerBadge';

const clock = value => {const seconds=Math.max(0,Math.floor(value||0));return `${String(Math.floor(seconds/60)).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}`;};
function periodRange(kind, timezone) {
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:timezone,year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
  const date=Object.fromEntries(parts.map(part=>[part.type,part.value]));
  const end=new Date(`${date.year}-${date.month}-${date.day}T12:00:00Z`);
  if(kind==='yesterday')end.setUTCDate(end.getUTCDate()-1);
  const start=new Date(end);if(kind==='week')start.setUTCDate(start.getUTCDate()-6);
  return {from:start.toISOString().slice(0,10),to:end.toISOString().slice(0,10)};
}
function Wave({index=0}) {return <svg className="rats-track" aria-hidden="true" viewBox="0 0 96 32" preserveAspectRatio="none"><g style={{animationDelay:`-${index*.81}s`}}>{Array.from({length:48},(_,j)=>{const h=2+12*Math.abs(Math.sin((j%24)*17+index)*Math.cos((j%24)*.3));return <path key={j} d={`M${2+j*4} ${16-h}v${2*h}`} stroke="currentColor" strokeWidth="2" />;})}</g></svg>;}

export default function Dashboard({ onNavigate, onCreateCampaign, refreshKey, isAdmin=true }) {
  const [period,setPeriod]=useState('today');
  const [dashboard,setDashboard]=useState(null),[report,setReport]=useState(null),[calls,setCalls]=useState([]);
  const [error,setError]=useState(''),[loading,setLoading]=useState(true),[tick,setTick]=useState(Date.now());
  const request=useRef(0);
  const previousPeriod=useRef(period);
  useEffect(()=>{
    const controller=new AbortController(),id=++request.current;
    setLoading(true);setError('');
    if(previousPeriod.current!==period){setReport(null);setCalls([]);previousPeriod.current=period;}
    (async()=>{
      const current=await api('/dashboard',{cache:false,signal:controller.signal});
      if(controller.signal.aborted||id!==request.current)return;
      if(!current?.ok)throw new Error('Не удалось загрузить обзор');
      setDashboard(current);
      const range=periodRange(period,current.timezone||'Europe/Moscow');
      const [stats,journal]=await Promise.all([
        api(`/analytics?${new URLSearchParams(range)}`,{cache:false,signal:controller.signal}),
        api('/calls',{method:'POST',readOnly:true,cache:false,signal:controller.signal,body:{...range,limit:5,offset:0}}),
      ]);
      if(controller.signal.aborted||id!==request.current)return;
      if(!stats?.ok||!journal?.ok)throw new Error('Не удалось загрузить статистику звонков');
      setReport(stats);setCalls(journal.calls||[]);
    })().catch(reason=>{if(!controller.signal.aborted)setError(reason.message);}).finally(()=>{if(!controller.signal.aborted&&id===request.current)setLoading(false);});
    return ()=>controller.abort();
  },[period,refreshKey]);
  useEffect(()=>{const timer=setInterval(()=>setTick(Date.now()),1000);return()=>clearInterval(timer);},[]);
  const active=dashboard?.active_calls||[],operators=dashboard?.operators||[];
  const online=operators.filter(operator=>['free','busy','break'].includes(operator.status)).length;
  let series;
  if(period==='week')series=(report?.by_day||[]).map(day=>({label:new Date(`${day.day}T12:00:00Z`).toLocaleDateString('ru-RU',{weekday:'short'}),value:day.calls??day.total??0}));
  else {
    const totals=Array.from({length:24},(_,hour)=>({label:String(hour).padStart(2,'0'),value:(report?.by_hour||[]).filter(row=>row.hour===hour).reduce((sum,row)=>sum+Number(row.calls||0),0)}));
    const used=totals.map((row,index)=>row.value?index:-1).filter(index=>index>=0);
    series=totals.slice(Math.min(8,...used),Math.max(18,...used)+1);
  }
  const max=Math.max(1,...series.map(row=>row.value)),timezone=dashboard?.timezone||'Europe/Moscow';
  const mine=operators[0];
  const statusNames={free:'Свободен',busy:'В разговоре',break:'Перерыв',offline:'Офлайн'};
  return <div className="rats-dashboard">
    <div className="row"><h1>Обзор</h1><div className="actions">{[['today','Сегодня'],['yesterday','Вчера'],['week','Неделя']].map(([value,label])=><button key={value} className={period===value?'hot':''} aria-pressed={period===value} onClick={()=>setPeriod(value)}>{label}</button>)}{isAdmin&&<button onClick={onCreateCampaign||(()=>onNavigate?.('campaigns'))}>＋ Кампания</button>}</div></div>
    {!isAdmin&&<p className="personal-scope">Личная статистика · только ваши звонки</p>}
    {error&&<p role="alert" className="bad">{error}</p>}
    <div className="stats" aria-busy={loading}>
      <div className="card"><small>Всего звонков</small><b><AnimatedNumber value={report?.summary?.total}/></b></div>
      <div className="card"><small>Дозвон — ответ сети</small><b><AnimatedNumber value={report?.summary?.network_answer_rate} suffix="%" decimals={1}/></b></div>
      <div className="card"><small>В очереди сейчас</small><b><AnimatedNumber value={dashboard?.acd_queued}/></b></div>
      <div className="card"><small>{isAdmin?'Операторы онлайн':'Мой статус'}</small><b>{isAdmin?<><AnimatedNumber value={dashboard?online:undefined}/><span>/{operators.length}</span></>:<span className="my-status">{statusNames[mine?.status]||'—'}</span>}</b></div>
    </div>
    <div className="pair"><div className="card"><div className="line"><h2>На линии</h2><small>{active.length} звонков</small></div>
      {!active.length?<p className="empty-state">Активных звонков нет</p>:active.map((call,index)=>{
        const operator=operators.find(row=>String(row.id)===String(call.operator_id));
        const elapsed=Math.max(0,(tick-new Date(call.started_at).getTime())/1000);
        return <div className="phone" key={call.id}><div>{call.operator_name||call.contact_name||'Клиент'}<small>{operator?.extension||operator?.ext?`Вн. ${operator.extension||operator.ext}`:call.contact_phone||'Соединение'}</small></div><Wave index={index}/><span>{clock(elapsed)}</span></div>;
      })}
    </div><div className="card"><div className="line"><h2>Звонки по {period==='week'?'дням':'часам'}</h2><small>{timezone}</small></div><div className="chart" aria-label="Количество звонков">{series.map((row,index)=><i key={row.label} title={`${row.label}: ${row.value} звонков`} style={{'--bar':index,height:`${100*row.value/max}%`}}><small>{row.label}</small></i>)}</div>{!series.some(row=>row.value>0)&&<small>За выбранный период звонков нет</small>}</div></div>
    <article className="card"><div className="line"><h2>Последние звонки</h2><button className="link" onClick={()=>onNavigate?.('journal')}>Весь журнал →</button></div><div className="scroll"><table><thead><tr>{['Время','Контакт','Направление','Оператор','Длительность','Результат'].map(label=><th key={label}>{label}</th>)}</tr></thead><tbody>
      {calls.map(call=><tr key={`${call.source}:${call.id}`}><td>{new Date(call.started_at).toLocaleTimeString('ru-RU',{timeZone:timezone})}<small>{new Date(call.started_at).toLocaleDateString('ru-RU',{timeZone:timezone})}</small></td><td>{call.contact_name||'Клиент'}<small>{call.contact_phone}</small></td><td>{call.direction==='in'?'Входящий':'Исходящий'} <span className={call.direction==='in'?'good':'out'}>{call.direction==='in'?'↓':'↑'}</span></td><td>{call.operator_name||'—'}</td><td>{clock(call.duration_sec)}</td><td><span className={call.outcome==='reached'?'good':'bad'}>{call.outcome==='reached'?'Дозвон':call.outcome==='not_reached'?'Не дозвон':'Ожидание'}</span>{call.direction==='out'&&<AnswerBadge call={call}/>}</td></tr>)}
      {!calls.length&&<tr><td colSpan="6" className="empty-state">{loading?'Загрузка…':'Записи не найдены'}</td></tr>}
    </tbody></table></div></article>
  </div>;
}
