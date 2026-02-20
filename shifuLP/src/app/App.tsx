import React, { useEffect } from 'react';
import { Nav } from './components/modern/Nav';
import { Hero } from './components/modern/Hero';
import { Scale } from './components/modern/Scale';
import { USP } from './components/modern/USP';
import { Leaderboard } from './components/modern/Leaderboard';
import { BuyerJourney } from './components/modern/BuyerJourney';
import { TrustGap } from './components/modern/TrustGap';
import { SourceIntelligence } from './components/modern/SourceIntelligence';
import { ActionPreview } from './components/modern/ActionPreview';
import { CTASection } from './components/modern/CTASection';
import { Footer } from './components/modern/Footer';

export default function App() {
  useEffect(() => {
    document.documentElement.style.scrollBehavior = 'smooth';
    return () => { document.documentElement.style.scrollBehavior = 'auto'; };
  }, []);

  return (
    <div className="min-h-screen bg-[#0A0A0F] text-white font-sans selection:bg-violet-500/30 overflow-x-hidden relative">
      {/* Noise texture overlay */}
      <div className="fixed inset-0 opacity-[0.02] pointer-events-none z-0" style={{backgroundImage: `url("data:image/svg+xml,%3Csvg viewBox='0 0 256 256' xmlns='http://www.w3.org/2000/svg'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.9' numOctaves='4' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)' opacity='1'/%3E%3C/svg%3E")`}} />
      
      {/* Ambient violet orbs */}
      <div className="fixed top-1/4 -left-32 w-96 h-96 bg-violet-600/10 rounded-full blur-3xl pointer-events-none" />
      <div className="fixed bottom-1/3 -right-32 w-96 h-96 bg-purple-600/8 rounded-full blur-3xl pointer-events-none" />
      
      <Nav />
      <main className="relative z-10">
        <Hero />
        <Scale />
        <USP />
        <Leaderboard />
        <BuyerJourney />
        <TrustGap />
        <SourceIntelligence />
        <ActionPreview />
        <CTASection />
      </main>
      <Footer />
    </div>
  );
}