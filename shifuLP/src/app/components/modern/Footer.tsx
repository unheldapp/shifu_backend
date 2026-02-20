import React from 'react';

export function Footer() {
  return (
    <footer className="border-t border-violet-500/20 bg-white/[0.05] backdrop-blur-xl shadow-2xl shadow-violet-500/5">
      <div className="max-w-7xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-4 text-sm text-zinc-400 py-10 px-6">
        <div className="flex items-center gap-2">
          <span className="text-white font-semibold text-violet-200">ShifuHQ</span>
          <span className="text-zinc-600">·</span>
          <span>AI Brand Intelligence</span>
        </div>
        <div className="flex items-center gap-4">
          <span>Built in India 🇮🇳</span>
          <span className="text-zinc-600">·</span>
          <span>© 2026</span>
        </div>
      </div>
    </footer>
  );
}