import React from 'react';
import {afterEach,expect,it,vi} from 'vitest';
import {cleanup,fireEvent,render,screen,within} from '@testing-library/react';
import Sidebar from './components/Sidebar';

afterEach(cleanup);
it.each([
  ['admin',['Обзор','Кампании','Журнал звонков','Пул номеров','Операторы / ACD','Отчёты','Настройки']],
  ['operator',['Обзор','Кампании','Журнал звонков','Пул номеров','Операторы / ACD']],
])('renders only the designer-approved tabs for %s', (role,labels)=>{
  const navigate=vi.fn();
  render(<Sidebar user={{role,login:role}} activeTab="dashboard" setActiveTab={navigate} menuOpen={false}/>);
  const rail=document.querySelector('.rn-rail');
  expect(within(rail).getAllByRole('button').map(button=>button.getAttribute('aria-label'))).toEqual([...labels,'Выйти из системы']);
  for(const label of ['Контакты и базы','Шаблоны и сценарии','Чёрный список','Админские логи'])expect(screen.queryByRole('button',{name:label})).toBeNull();
  fireEvent.click(within(rail).getByRole('button',{name:'Журнал звонков',exact:true}));
  expect(navigate).toHaveBeenCalledWith('journal');
});
