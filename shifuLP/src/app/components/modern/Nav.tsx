import React, { useState, useEffect } from 'react';
import { BRAND_REPORT_URL } from '../../config';
import { DS } from './designSystem';

export function Nav() {
  const [scrolled, setScrolled] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);

  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 40);
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  return (
    <nav className={`fixed top-0 left-0 right-0 z-50 transition-all duration-300 ${scrolled ? `${DS.glass} border-b` : 'bg-transparent'}`}
         style={scrolled ? { backgroundImage: DS.noise } : {}}>
      <div className="max-w-7xl mx-auto px-6 h-16 flex items-center justify-between">
        <a href="/" className="text-xl font-semibold tracking-tight text-white hover:text-violet-400 transition-colors">
          ShifuHQ
        </a>
        
        <div className="hidden md:flex items-center gap-8">
          <a href="#journey" className="text-sm text-zinc-400 hover:text-white transition-colors">How It Works</a>
          <a href="#leaderboard" className="text-sm text-zinc-400 hover:text-white transition-colors">Rankings</a>
          <a href="#intelligence" className="text-sm text-zinc-400 hover:text-white transition-colors">Intelligence</a>
          <a href={BRAND_REPORT_URL} 
             className={`text-sm text-white px-4 py-2 ${DS.card} bg-gradient-to-r from-violet-500 to-purple-600 hover:from-violet-400 hover:to-purple-500 transition-all transform hover:scale-105 ${DS.accentGlow}`}>
            Check Your Brand
          </a>
        </div>

        <button className="md:hidden text-white hover:text-violet-400 transition-colors" onClick={() => setMenuOpen(!menuOpen)}>
          <svg className="w-6 h-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            {menuOpen ? 
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" /> : 
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
            }
          </svg>
        </button>
      </div>

      {menuOpen && (
        <div className={`md:hidden ${DS.glass} border-t px-6 py-4 flex flex-col gap-4`}
             style={{ backgroundImage: DS.noise }}>
          <a href="#journey" className="text-sm text-zinc-400 hover:text-white transition-colors" onClick={() => setMenuOpen(false)}>How It Works</a>
          <a href="#leaderboard" className="text-sm text-zinc-400 hover:text-white transition-colors" onClick={() => setMenuOpen(false)}>Rankings</a>
          <a href="#intelligence" className="text-sm text-zinc-400 hover:text-white transition-colors" onClick={() => setMenuOpen(false)}>Intelligence</a>
          <a href={BRAND_REPORT_URL} 
             className={`text-sm text-white px-4 py-2 ${DS.card} bg-gradient-to-r from-violet-500 to-purple-600 text-center ${DS.accentGlow}`}
             onClick={() => setMenuOpen(false)}>
            Check Your Brand
          </a>
        </div>
      )}
    </nav>
  );
}