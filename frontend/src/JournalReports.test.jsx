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

it('automatically applies journal filters and exports them from one format menu',async()=>{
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
  expect(screen.queryByLabelText('Технический статус')).toBeNull();
  expect(screen.queryByRole('button',{name:'Применить'})).toBeNull();
  await waitFor(()=>expect(api).toHaveBeenLastCalledWith('/calls',expect.objectContaining({cache:false,body:expect.objectContaining({direction:'missed',result:'not_reached',operator_id:'operator-one',pool_number:'+79990001001',number:'999555',from:'2026-12-01',to:'2026-12-02'})})));
  for(const name of ['CSV','Excel (.xlsx)']){
    fireEvent.click(screen.getByRole('button',{name:'Экспорт',exact:true}));
    fireEvent.click(screen.getByRole('menuitem',{name,exact:true}));
    const url=new URL(openWithTicket.mock.calls.at(-1)[0],'https://ats.example.invalid');
    expect(url.searchParams.get('direction')).toBe('missed');
    expect(url.searchParams.get('operator_id')).toBe('operator-one');
    expect(url.searchParams.get('pool_number')).toBe('+79990001001');
    expect(url.searchParams.get('number')).toBe('999555');
    expect(url.searchParams.get('result')).toBe('not_reached');
    expect(url.searchParams.get('from')).toBe('2026-12-01');
    expect(url.searchParams.has('status')).toBe(false);
    expect(url.searchParams.has('offset')).toBe(false);
  }
});

it('paginates on the server, resets the page after automatic filtering and exports the selection immediately',async()=>{
  mockApi();render(<Journal />);await screen.findByText('Клиент');
  fireEvent.click(screen.getByRole('button',{name:'Далее'}));
  await waitFor(()=>expect(api).toHaveBeenLastCalledWith('/calls',expect.objectContaining({body:expect.objectContaining({offset:50})})));
  fireEvent.change(screen.getByLabelText('Результат'),{target:{value:'reached'}});
  fireEvent.click(screen.getByRole('button',{name:'Экспорт',exact:true}));
  fireEvent.click(screen.getByRole('menuitem',{name:'CSV',exact:true}));
  const url=new URL(openWithTicket.mock.calls.at(-1)[0],'https://ats.example.invalid');
  expect(url.searchParams.get('result')).toBe('reached');
  expect(url.searchParams.has('offset')).toBe(false);
  await waitFor(()=>expect(api).toHaveBeenLastCalledWith('/calls',expect.objectContaining({body:expect.objectContaining({offset:0,result:'reached'})})));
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
  // Connection details stay in the table; the duplicate summary card is gone.
  expect(screen.getAllByText('Соединения с оператором')).toHaveLength(1);
});

it('applies number, operator, result and minimum sample size to the report and both exports',async()=>{
  mockApi();render(<Reports />);
  await screen.findByRole('option',{name:'Илья'});
  fireEvent.change(screen.getByLabelText('Номер из пула'),{target:{value:'+79990001001'}});
  fireEvent.change(screen.getByLabelText('Оператор'),{target:{value:'operator-one'}});
  fireEvent.change(screen.getByLabelText('Результат'),{target:{value:'reached'}});
  fireEvent.change(screen.getByLabelText('Минимум попыток'),{target:{value:'25'}});
  await waitFor(()=>{
    const path=api.mock.calls.filter(([url])=>url.startsWith('/analytics?')).at(-1)[0];
    expect(new URL(path,'https://ats.example.invalid').searchParams.get('min_attempts')).toBe('25');
  });
  for(const name of ['CSV','Excel (.xlsx)']){
    fireEvent.click(screen.getByRole('button',{name:'Экспорт',exact:true}));
    fireEvent.click(screen.getByRole('menuitem',{name,exact:true}));
    const url=new URL(openWithTicket.mock.calls.at(-1)[0],'https://ats.example.invalid');
    expect(url.searchParams.get('pool_number')).toBe('+79990001001');
    expect(url.searchParams.get('operator_id')).toBe('operator-one');
    expect(url.searchParams.get('result')).toBe('reached');
    expect(url.searchParams.get('min_attempts')).toBe('25');
  }
  fireEvent.click(screen.getByRole('button',{name:'Сбросить',exact:true}));
  await waitFor(()=>{
    const path=api.mock.calls.filter(([url])=>url.startsWith('/analytics?')).at(-1)[0];
    const params=new URL(path,'https://ats.example.invalid').searchParams;
    expect(params.has('operator_id')).toBe(false);
    expect(params.has('result')).toBe(false);
    expect(params.has('pool_number')).toBe(false);
    expect(params.get('min_attempts')).toBe('10');
  });
});

it('keeps the player mounted and export usable while live invalidations arrive',async()=>{
  vi.spyOn(HTMLMediaElement.prototype,'pause').mockImplementation(()=>{});
  vi.spyOn(HTMLMediaElement.prototype,'load').mockImplementation(()=>{});
  const recorded={...calls,calls:[{...calls.calls[0],recording:'/api/v2/recordings/11111111-1111-4111-8111-111111111111'}]};
  api.mockImplementation(async(path)=>path==='/call-filter-options'?options:recorded);
  const view=render(<Journal refreshKey={1} />);
  fireEvent.click(await screen.findByRole('button',{name:'Прослушать'}));
  const audio=screen.getByLabelText('Запись разговора');
  view.rerender(<Journal refreshKey={2} />);
  expect(screen.getByLabelText('Запись разговора')).toBe(audio);
  expect(screen.getByRole('button',{name:'Экспорт',exact:true}).disabled).toBe(false);
  fireEvent.click(screen.getByRole('button',{name:'Экспорт',exact:true}));
  fireEvent.click(screen.getByRole('menuitem',{name:'CSV',exact:true}));
  expect(openWithTicket).toHaveBeenCalled();
  await waitFor(()=>expect(screen.getByLabelText('Запись разговора')).toBe(audio));
  view.unmount();vi.restoreAllMocks();
});

it('switches report date presets dynamically without a separate apply action',async()=>{
  mockApi();render(<Reports />);await screen.findByText('Номеров в пуле');
  fireEvent.click(screen.getByRole('button',{name:'Сегодня',exact:true}));
  const date=screen.getByLabelText('От',{exact:true}).value;
  expect(screen.getByLabelText('До',{exact:true}).value).toBe(date);
  await waitFor(()=>{
    const path=api.mock.calls.filter(([url])=>url.startsWith('/analytics?')).at(-1)[0];
    const params=new URL(path,'https://ats.example.invalid').searchParams;
    expect(params.get('from')).toBe(date);expect(params.get('to')).toBe(date);
  });
  expect(screen.queryByRole('button',{name:'Применить'})).toBeNull();
});

it('keeps export enabled during an initial slow read and closes its format menu on Escape',()=>{
  api.mockImplementation(path=>path==='/call-filter-options'?Promise.resolve(options):new Promise(()=>{}));
  render(<Journal />);
  const button=screen.getByRole('button',{name:'Экспорт',exact:true});
  expect(button.disabled).toBe(false);
  fireEvent.click(button);
  expect(screen.getByRole('menu',{name:'Формат выгрузки'})).toBeTruthy();
  fireEvent.keyDown(screen.getByRole('menuitem',{name:'CSV',exact:true}),{key:'Escape'});
  expect(screen.queryByRole('menu')).toBeNull();
  expect(document.activeElement).toBe(button);
});
