import React from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Journal from './pages/Journal';
import Reports from './pages/Reports';
import { api, openWithTicket } from './api';

vi.mock('./api', () => ({ api: vi.fn(), openWithTicket: vi.fn() }));
afterEach(() => {cleanup();vi.resetAllMocks();});

const options={ok:true,operators:[{id:'operator-one',name:'Илья'}],numbers:[{id:'pool-one',phone:'+79990001001'}]};
const calls={ok:true,total:250,timezone:'Europe/Moscow',calls:[{id:'call-one',source:'attempt',contact_name:'Клиент',contact_phone:'+79995559900',caller_id:'+79990001001',started_at:'2026-12-01T10:00:00Z',direction:'out',operator_name:'Илья',outcome:'reached',status:'completed',duration_sec:30}]};
const report={ok:true,period:{from:'2026-12-01',to:'2026-12-01',timezone:'Europe/Moscow'},summary:{total:20,network_answers:12,network_answer_rate:60},
  by_number:[{id:'pool-one',number:'+79990001001',enabled:true,outgoing_attempts:20,network_answers:12,answer_rate:60,operator_connections:8,connection_rate:40}],
  best_number:{number:'+79990001001',outgoing_attempts:20,network_answers:12,answer_rate:60},
  pool_summary:{numbers:1,outgoing_attempts:20,network_answers:12,answer_rate:60,operator_connections:8,connection_rate:40,min_attempts:10}};

function mockApi(){
  api.mockImplementation(async(path)=>path==='/call-filter-options'?options:path==='/calls'?calls:path.startsWith('/analytics?')?report:{ok:true});
}

it('applies every journal filter on the server and exports the same filters to CSV and Excel',async()=>{
  mockApi();render(<Journal />);
  await screen.findByText('Клиент');
  await screen.findByRole('option',{name:'Илья'});
  fireEvent.change(screen.getByLabelText('Направление'),{target:{value:'missed'}});
  fireEvent.change(screen.getByLabelText('Результат'),{target:{value:'not_reached'}});
  fireEvent.change(screen.getByLabelText('Оператор'),{target:{value:'operator-one'}});
  fireEvent.change(screen.getByLabelText('Номер из пула'),{target:{value:'+79990001001'}});
  fireEvent.change(screen.getByLabelText('Телефон клиента'),{target:{value:'999555'}});
  fireEvent.change(screen.getByLabelText('От'),{target:{value:'2026-12-01'}});
  fireEvent.change(screen.getByLabelText('До'),{target:{value:'2026-12-02'}});
  fireEvent.change(screen.getByLabelText('Технический статус'),{target:{value:'failed'}});
  fireEvent.click(screen.getByRole('button',{name:'Применить'}));
  await waitFor(()=>expect(api).toHaveBeenLastCalledWith('/calls',expect.objectContaining({cache:false,body:expect.objectContaining({direction:'missed',result:'not_reached',operator_id:'operator-one',pool_number:'+79990001001',number:'999555',from:'2026-12-01',to:'2026-12-02',status:'failed'})})));
  for(const name of ['Экспорт CSV','Экспорт Excel']){
    fireEvent.click(screen.getByRole('button',{name}));
    const url=new URL(openWithTicket.mock.calls.at(-1)[0],'https://ats.example.invalid');
    expect(url.searchParams.get('direction')).toBe('missed');
    expect(url.searchParams.get('operator_id')).toBe('operator-one');
    expect(url.searchParams.get('pool_number')).toBe('+79990001001');
    expect(url.searchParams.get('number')).toBe('999555');
    expect(url.searchParams.get('result')).toBe('not_reached');
    expect(url.searchParams.get('from')).toBe('2026-12-01');
    expect(url.searchParams.get('status')).toBe('failed');
    expect(url.searchParams.has('offset')).toBe(false);
  }
});

it('paginates on the server and keeps draft filters out of an export until they are applied',async()=>{
  mockApi();render(<Journal />);await screen.findByText('Клиент');
  fireEvent.click(screen.getByRole('button',{name:'Далее'}));
  await waitFor(()=>expect(api).toHaveBeenLastCalledWith('/calls',expect.objectContaining({body:expect.objectContaining({offset:100})})));
  fireEvent.change(screen.getByLabelText('Результат'),{target:{value:'reached'}});
  fireEvent.click(screen.getByRole('button',{name:'Экспорт CSV'}));
  const url=new URL(openWithTicket.mock.calls.at(-1)[0],'https://ats.example.invalid');
  expect(url.searchParams.has('result')).toBe(false);
  expect(url.searchParams.has('offset')).toBe(false);
});

it('shows only pool numbers and their network conversion in the number report',async()=>{
  mockApi();render(<Reports />);
  await screen.findByText('Номеров в пуле');
  fireEvent.click(screen.getByRole('button',{name:'Статистика по номерам'}));
  expect(screen.getByText('Лучший номер по ответам сети')).toBeTruthy();
  expect(screen.getByText('12 ответов / 20 исходящих попыток')).toBeTruthy();
  const table=within(screen.getByRole('table'));
  expect(table.getByText('+79990001001')).toBeTruthy();
  expect(table.getByText('Исходящие попытки')).toBeTruthy();
  expect(table.getByText('Ответы сети')).toBeTruthy();
  expect(table.queryByText('+79995559900')).toBeNull();
  expect(screen.queryByText('Уникальных входящих')).toBeNull();
  expect(screen.queryByLabelText('Телефон клиента')).toBeNull();
});

it('applies number, operator, result and minimum sample size to the report and both exports',async()=>{
  mockApi();render(<Reports />);
  await screen.findByRole('option',{name:'Илья'});
  fireEvent.change(screen.getByLabelText('Номер из пула'),{target:{value:'+79990001001'}});
  fireEvent.change(screen.getByLabelText('Оператор'),{target:{value:'operator-one'}});
  fireEvent.change(screen.getByLabelText('Результат'),{target:{value:'reached'}});
  fireEvent.change(screen.getByLabelText('Минимум попыток для сравнения'),{target:{value:'25'}});
  fireEvent.click(screen.getByRole('button',{name:'Применить'}));
  await waitFor(()=>{
    const path=api.mock.calls.filter(([url])=>url.startsWith('/analytics?')).at(-1)[0];
    expect(new URL(path,'https://ats.example.invalid').searchParams.get('min_attempts')).toBe('25');
  });
  for(const name of ['Экспорт аналитики CSV','Экспорт Excel']){
    fireEvent.click(screen.getByRole('button',{name}));
    const url=new URL(openWithTicket.mock.calls.at(-1)[0],'https://ats.example.invalid');
    expect(url.searchParams.get('pool_number')).toBe('+79990001001');
    expect(url.searchParams.get('operator_id')).toBe('operator-one');
    expect(url.searchParams.get('result')).toBe('reached');
    expect(url.searchParams.get('min_attempts')).toBe('25');
  }
});

it('keeps the recording player mounted during a live journal refresh',async()=>{
  vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{});
  vi.spyOn(HTMLMediaElement.prototype,'load').mockImplementation(()=>{});
  let finish;
  let pending=false;
  const recorded={...calls,calls:[{...calls.calls[0],recording:'/api/v2/recordings/11111111-1111-4111-8111-111111111111'}]};
  api.mockImplementation(async(path)=>path==='/call-filter-options'?options:pending?new Promise(resolve=>{finish=resolve;}):recorded);
  const view=render(<Journal refreshKey={1} />);
  fireEvent.click(await screen.findByRole('button',{name:'Прослушать'}));
  const audio=screen.getByLabelText('Запись разговора');
  pending=true;view.rerender(<Journal refreshKey={2} />);
  expect(screen.getByLabelText('Запись разговора')).toBe(audio);
  finish(recorded);
  await waitFor(()=>expect(screen.getByLabelText('Запись разговора')).toBe(audio));
  view.unmount();vi.restoreAllMocks();
});
