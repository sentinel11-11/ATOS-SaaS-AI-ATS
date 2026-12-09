import React from 'react';
import {afterEach, expect, it, vi} from 'vitest';
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import Operators from './pages/Operators';
import {api} from './api';

vi.mock('./api',()=>({api:vi.fn()}));
afterEach(cleanup);
afterEach(()=>vi.restoreAllMocks());

it('shows and clears the forwarding number even when the operator uses SIP', async()=>{
  api.mockImplementation(async(path)=>path==='/acd'?{operators:[{
    id:'operator',name:'Manager',login:'operator711',extension:'711',status:'free',
    connection_method:'sip',mobile_phone:'+79990001000',
  }],acd:[]}:{ok:true});
  render(<Operators addToast={vi.fn()} isAdmin />);
  await screen.findByText('Переадресация: +79990001000');
  fireEvent.click(screen.getByRole('button',{name:'Настроить подключение'}));
  const phone=screen.getByLabelText('Номер переадресации менеджера');
  expect(phone.value).toBe('+79990001000');
  fireEvent.change(phone,{target:{value:''}});
  fireEvent.click(screen.getByRole('button',{name:'Сохранить подключение'}));
  await waitFor(()=>expect(api).toHaveBeenCalledWith('/operators/operator/connection',{
    body:{connection_method:'sip',mobile_phone:''},
  }));
});
