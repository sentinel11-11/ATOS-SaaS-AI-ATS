import React from 'react';
import { Radio } from 'lucide-react';

export default function Topbar({ user, opStatus, onStatusChange, activeCallsCount }) {
  const isOperator = user?.role === 'operator';
  if (!isOperator && !activeCallsCount) return null;

  return (
    <header className="sticky top-0 z-10 flex flex-wrap items-center justify-between gap-2 px-3 md:px-6 py-3 bg-[#070d17]/80 backdrop-blur-md border-b border-line min-w-0">
      <div className="flex flex-wrap items-center gap-3 min-w-0 max-w-full">
        {activeCallsCount > 0 && (
          <div className="flex items-center gap-2 px-3 py-1 rounded-full bg-acc/20 border border-acc/40 text-acc2 text-xs font-semibold pulse-active">
            <Radio className="w-3.5 h-3.5" />
            <span>Активных вызовов: {activeCallsCount}</span>
          </div>
        )}
      </div>

      {/* Actions / Status */}
      <div className="flex flex-wrap items-center gap-3 min-w-0 max-w-full">
        {/* Operator Quick Status Toggle */}
        {isOperator && (
          <div className="flex bg-[#0a1628] border border-line rounded-xl p-1 gap-1">
            <button
              onClick={() => onStatusChange?.('free')}
              className={`px-3 py-1 rounded-lg text-xs font-semibold transition-all ${
                opStatus === 'free' ? 'bg-gradient-to-r from-[#22c68c] to-[#159a6e] text-white shadow-sm' : 'text-muted hover:text-white'
              }`}
            >
              Свободен
            </button>
            <button
              onClick={() => onStatusChange?.('break')}
              className={`px-3 py-1 rounded-lg text-xs font-semibold transition-all ${
                opStatus === 'break' ? 'bg-gradient-to-r from-[#ffd166] to-[#f0a832] text-[#3a2800] shadow-sm' : 'text-muted hover:text-white'
              }`}
            >
              Перерыв
            </button>
          </div>
        )}
      </div>
    </header>
  );
}
