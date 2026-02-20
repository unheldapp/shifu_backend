import React, { useRef } from 'react';
import { motion, useInView } from 'motion/react';
import { DS } from './designSystem';

const usps = [
  {
    icon: '👀',
    title: 'See What AI Says Behind Your Back',
    description: 'We monitor every AI recommendation in your category. Who\'s winning. Who\'s losing. Updated weekly.',
    delay: 0.1
  },
  {
    icon: '🔍',
    title: 'Know WHY You\'re Invisible',
    description: 'It\'s not random. AI pulls from specific sources. We trace every citation back to the website that influenced it.',
    delay: 0.2
  },
  {
    icon: '📋',
    title: 'Get a Playbook, Not a Dashboard',
    description: 'We don\'t just show data. We tell you exactly which 5 publications to target, which content to create, which keywords to own.',
    delay: 0.3
  },
  {
    icon: '📊',
    title: 'Track Your Competitors in Real-Time',
    description: 'See how your share of AI recommendations changes week over week. Know if you\'re gaining or losing ground.',
    delay: 0.4
  }
];

export function USP() {
  const ref = useRef(null);
  const inView = useInView(ref, { once: true, margin: '-100px' });

  return (
    <section ref={ref} className="py-24 bg-gradient-to-b from-[#0A0A0F] to-slate-950 relative overflow-hidden">
      {/* Background elements */}
      <div className="absolute inset-0">
        <div className="absolute top-1/2 left-1/4 w-72 h-72 bg-violet-500/5 rounded-full blur-3xl" />
        <div className="absolute bottom-1/4 right-1/3 w-96 h-96 bg-purple-500/5 rounded-full blur-2xl" />
      </div>

      <div className="max-w-7xl mx-auto px-6 relative">
        {/* Section Header */}
        <motion.div
          initial={{ opacity: 0, y: 30 }}
          animate={inView ? { opacity: 1, y: 0 } : {}}
          transition={{ duration: 0.8 }}
          className="text-center mb-16"
        >
          <span className={`inline-block text-xs font-medium tracking-widest uppercase ${DS.accent} border border-violet-500/30 px-4 py-2 ${DS.card} mb-6 bg-violet-500/10`}>
            Why CMOs Choose ShifuHQ
          </span>
          
          <h2 className="text-4xl sm:text-5xl font-bold leading-tight text-white mb-6 max-w-3xl mx-auto">
            Stop playing catch-up.
            <br />
            <span className="text-zinc-400">Start playing to win.</span>
          </h2>
          
          <p className="text-xl text-zinc-400 max-w-2xl mx-auto">
            The only AI brand intelligence platform built for marketing leaders who need results, not just reports.
          </p>
        </motion.div>

        {/* USP Grid */}
        <div className="grid md:grid-cols-2 lg:grid-cols-2 gap-8 max-w-6xl mx-auto">
          {usps.map((usp, index) => (
            <motion.div
              key={index}
              initial={{ opacity: 0, y: 40 }}
              animate={inView ? { opacity: 1, y: 0 } : {}}
              transition={{ duration: 0.8, delay: usp.delay }}
              className={`${DS.glass} ${DS.glassHover} ${DS.card} p-8 relative overflow-hidden group cursor-pointer transition-all duration-500 transform hover:scale-[1.02]`}
              style={{ backgroundImage: DS.noise }}
              whileHover={{ y: -8 }}
            >
              {/* Gradient border effect on hover */}
              <div className="absolute inset-0 bg-gradient-to-r from-violet-500/20 via-purple-500/20 to-fuchsia-500/20 opacity-0 group-hover:opacity-100 transition-opacity duration-500 rounded-2xl" />
              <div className={`absolute inset-[1px] ${DS.glass} ${DS.card} group-hover:bg-white/[0.08]`} style={{ backgroundImage: DS.noise }} />
              
              {/* Content */}
              <div className="relative z-10">
                {/* Icon */}
                <div className="mb-6">
                  <div className={`w-14 h-14 ${DS.card} bg-gradient-to-br from-violet-500/20 to-purple-600/20 border border-violet-500/30 flex items-center justify-center text-2xl mb-4 group-hover:scale-110 transition-transform duration-300 ${DS.accentGlow}`}>
                    {usp.icon}
                  </div>
                </div>

                {/* Title */}
                <h3 className="text-xl font-bold text-white mb-4 leading-tight group-hover:text-violet-300 transition-colors duration-300">
                  {usp.title}
                </h3>

                {/* Description */}
                <p className="text-zinc-400 leading-relaxed group-hover:text-zinc-300 transition-colors duration-300">
                  {usp.description}
                </p>

                {/* Hover accent line */}
                <div className="absolute bottom-0 left-8 right-8 h-0.5 bg-gradient-to-r from-violet-500 to-purple-600 scale-x-0 group-hover:scale-x-100 transition-transform duration-500 origin-left" />
              </div>
            </motion.div>
          ))}
        </div>

        {/* Bottom CTA */}
        <motion.div
          initial={{ opacity: 0, y: 30 }}
          animate={inView ? { opacity: 1, y: 0 } : {}}
          transition={{ duration: 0.8, delay: 0.6 }}
          className="text-center mt-16"
        >
          <div className={`${DS.glass} ${DS.card} p-8 max-w-2xl mx-auto relative overflow-hidden`}
               style={{ backgroundImage: DS.noise }}>
            <div className="relative z-10">
              <h3 className="text-2xl font-bold text-white mb-4">
                Ready to see where you stand?
              </h3>
              <p className="text-zinc-400 mb-6">
                Get your brand's AI recommendation report in under 2 minutes.
              </p>
              <motion.a 
                href="/brand-report"
                className={`inline-block bg-gradient-to-r from-violet-500 to-purple-600 hover:from-violet-400 hover:to-purple-500 text-white font-semibold px-8 py-4 ${DS.card} transition-all ${DS.accentGlow} shadow-2xl`}
                whileHover={{ scale: 1.05 }}
                whileTap={{ scale: 0.95 }}
              >
                Get Your Free Report →
              </motion.a>
            </div>
            
            {/* Background accent */}
            <div className="absolute inset-0 bg-gradient-to-br from-violet-500/5 to-purple-600/5" />
          </div>
        </motion.div>
      </div>
    </section>
  );
}