import React, { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import AmdSettings from './components/AmdSettings';
import { AnswerReview, AmdQuality, ShadowBadge } from './components/AmdShadow';
import PoolAmdTable from './components/PoolAmdTable';
import Journal from './pages/Journal';
import { api, openWithTicket } from './api';

vi.mock('./api', () => ({ api: vi.fn(), openWithTicket: vi.fn() }));
afterEach(() => {cleanup();vi.resetAllMocks();});

it('automatically filters suspected robots and exports the selected answer type',async()=>{
  const call={id:'robot-call',source:'attempt',direction:'out',contact_name:'Клиент с защитником',outcome:'reached',answer_type:'robot',amd_status:'MACHINE',amd_cause:'INITIALSILENCE-2500-2500'};
  api.mockImplementation(async(path)=>path==='/call-filter-options'?{ok:true,operators:[],numbers:[]}:{ok:true,calls:[call],total:1});
  render(<Journal />);
  await screen.findByText('Клиент с защитником');
  expect(within(screen.getByRole('table')).getByText('Вероятно робот').title).toContain('не доказывает');
  fireEvent.change(screen.getByLabelText('Кто ответил (AMD)'),{target:{value:'robot'}});
  await waitFor(()=>expect(api).toHaveBeenLastCalledWith('/calls',expect.objectContaining({body:expect.objectContaining({answer_type:'robot'})})));
  fireEvent.change(screen.getByLabelText('Проверка AMD 2.0'),{target:{value:'disagree'}});
  await waitFor(()=>expect(api).toHaveBeenLastCalledWith('/calls',expect.objectContaining({body:expect.objectContaining({amd2_filter:'disagree'})})));
  fireEvent.click(screen.getByRole('button',{name:'Экспорт',exact:true}));
  fireEvent.click(screen.getByRole('menuitem',{name:'CSV',exact:true}));
  const search = new URL(openWithTicket.mock.calls.at(-1)[0],'https://ats.example').searchParams;
  expect(search.get('answer_type')).toBe('robot');
  expect(search.get('include_amd2')).toBe('true');
  expect(search.get('amd2_filter')).toBe('disagree');
});

it('compares only sufficient AMD samples and keeps missing classifications separate from zero robot rate',()=>{
  const rows=[
    {number:'+79990001001',network_answers:20,amd_checked:20,amd_humans:10,amd_robots:10,amd_determined:20,amd_robot_share:50,amd_coverage:100,amd_eligible:true},
    {number:'+79990001002',network_answers:20,amd_checked:20,amd_humans:20,amd_robots:0,amd_determined:20,amd_robot_share:0,amd_coverage:100,amd_eligible:true},
    {number:'+79990001003',network_answers:20,amd_checked:1,amd_unknown:1,amd_robot_share:null,amd_coverage:5,amd_eligible:false},
  ];
  render(<PoolAmdTable rows={rows} minimum={10} />);
  let table=screen.getAllByRole('row');
  expect(table[1].textContent).toContain('+79990001001');
  expect(table[3].textContent).toContain('Мало данных');
  expect(within(table[3]).getByText('—')).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Сортировка ответов AMD'),{target:{value:'fewest_robots'}});
  table=screen.getAllByRole('row');
  expect(table[1].textContent).toContain('+79990001002');
  expect(table[3].textContent).toContain('+79990001003');
});

it('starts AMD disabled and changes bounded tuning values only after enabling the explicit setting',()=>{
  function Form(){const [value,setValue]=useState({amd_enabled:false});return <AmdSettings value={value} onChange={(key,value)=>setValue(current=>({...current,[key]:value}))} />;}
  render(<Form />);
  expect(screen.getByLabelText('Проверять ответ клиента через AMD').checked).toBe(false);
  expect(screen.getByLabelText('Лимит проверки, мс').disabled).toBe(true);
  fireEvent.click(screen.getByLabelText('Проверять ответ клиента через AMD'));
  const limit=screen.getByLabelText('Лимит проверки, мс');
  expect(limit.disabled).toBe(false);
  fireEvent.change(limit,{target:{value:'3000'}});
  expect(screen.getByText(/до 3 с/)).toBeTruthy();
});

it('keeps shadow opt-in separate and respects disabled recording', () => {
  const change = vi.fn();
  const { rerender } = render(<AmdSettings value={{amd_enabled:true,record_calls:false}} onChange={change}/>);
  const toggle = screen.getByLabelText(/AMD 2.0 · сравнивать/);
  expect(toggle.disabled).toBe(true);
  rerender(<AmdSettings value={{amd_enabled:true,record_calls:true}} onChange={change}/>);
  expect(toggle.checked).toBe(false);
  fireEvent.click(toggle);
  expect(change).toHaveBeenCalledWith('amd2_enabled', true);
});

it('collects a review without sending a verification role or changing the call', async () => {
  const call = { id:'alpha', amd_review_key:'amd_operator', amd_verified:'human', amd2_label:'unknown',
    amd2_reason:'ringback', amd2:{label:'unknown',reason:'ringback',window_ms:5600,customer_ms:0,operator_ms:440} };
  api.mockResolvedValueOnce({ok:false}).mockResolvedValueOnce({ok:true});
  render(<><ShadowBadge call={call}/><AnswerReview call={call}/></>);
  expect(screen.getByText(/Повторяющиеся гудки/)).toBeTruthy();
  expect(screen.getByText(/Администратор отметил/)).toBeTruthy();
  fireEvent.change(screen.getByLabelText('Моя оценка'),{target:{value:'ringback'}});
  const save = screen.getByText('Сохранить оценку');
  fireEvent.click(save);
  await screen.findByRole('alert');
  fireEvent.click(save);
  await screen.findByText('Оценка сохранена');
  expect(save.disabled).toBe(true);
  expect(api).toHaveBeenCalledWith('/calls/alpha/amd-review',{body:{label:'ringback'}});
});

it('shows verified comparisons with abstentions and no invented accuracy', () => {
  const data = {requested:3, analyzed:3, disagreements:2, marked:1, verified:2, paired:0, diagnostics:{operator_only:1},
    models:[{model:'Asterisk AMD',correct:1,missed_human:1,false_human:0,abstained:0,coverage:100,accuracy:50},
      {model:'AMD 2.0',correct:0,missed_human:0,false_human:0,abstained:2,coverage:0,accuracy:null}]};
  const {rerender} = render(<AmdQuality data={data}/>);
  expect(screen.queryByRole('table')).toBeNull();
  rerender(<AmdQuality data={{...data,paired:2}}/>);
  expect(screen.getByText(/Слышен только оператор/)).toBeTruthy();
  expect(screen.getByText('50%')).toBeTruthy();
  expect(screen.getByText('—')).toBeTruthy();
});
