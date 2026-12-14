// Idle loop for each bot avatar: soft bob with squash and stretch, plus a blink. 3 s at 30 fps, 800x800.
const { chromium } = require('playwright-core');
const fs = require('fs');
const out = process.argv[2];
const eyes = (x, y, s, rot, blink) => `
  <g transform="translate(${x} ${y}) rotate(${rot}) scale(${s * 1.9} ${s * 1.9 * blink})" fill="#fff">
    <rect x="-34" y="-34" width="20" height="58" rx="10"/><rect x="14" y="-40" width="20" height="58" rx="10"/>
  </g>`;
const shapes = {
  news:   { color: '#8b5cf6', body: c => `<circle cx="320" cy="335" r="230" fill="${c}"/>`, e: [400, 230, 1, 18] },
  radar:  { color: '#3b82f6', body: c => `<path d="M320 70 C 390 190 520 300 520 400 A 200 200 0 0 1 120 400 C 120 300 250 190 320 70 Z" fill="${c}"/>`, e: [300, 400, 1, -18] },
  market: { color: '#22c55e', body: c => `<path d="M190 470 A 110 110 0 0 1 150 270 A 120 120 0 0 1 300 170 A 130 130 0 0 1 480 220 A 115 115 0 0 1 470 470 Z" fill="${c}"/>`, e: [360, 340, 1.1, 14] },
  english:{ color: '#f97316', body: c => `<rect x="105" y="150" width="430" height="390" rx="120" fill="${c}"/>`, e: [400, 280, 1, 10] },
};
const FRAMES = 90;
(async () => {
  const b = await chromium.launch({ channel: 'chrome', headless: true });
  const p = await b.newPage({ viewport: { width: 800, height: 800 } });
  for (const [k, s] of Object.entries(shapes).filter(([k]) => !process.argv[3] || k === process.argv[3])) {
    fs.mkdirSync(`${out}/${k}`, { recursive: true });
    for (let f = 0; f < FRAMES; f++) {
      const t = f / FRAMES;                                   // one loop
      const bob = Math.sin(t * 2 * Math.PI);                  // -1..1
      const y = -34 * bob;                                    // float up and down
      const sq = 1 + 0.05 * Math.sin(t * 4 * Math.PI);      // breathe twice per loop; frame 0 is the true shape (Telegram uses it as the still)
      // blink once, around 70% of the loop, for ~5 frames
      const d = Math.abs(t - 0.7) * FRAMES;
      const blink = d < 2.5 ? Math.max(0.12, d / 2.5) : 1;
      const [ex, ey, es, er] = s.e;
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="800" height="800" viewBox="0 0 640 640">
        <rect width="640" height="640" fill="#ffffff"/>
        <g transform="translate(320 ${560 + y}) scale(${1 / sq} ${sq}) translate(-320 -560) translate(320 330) scale(1.06) translate(-320 -330)">
          ${s.body(s.color)}${eyes(ex, ey, es, er, blink)}
        </g></svg>`;
      await p.setContent(`<html><body style="margin:0">${svg}</body></html>`);
      await p.screenshot({ path: `${out}/${k}/${String(f).padStart(3, '0')}.png`, clip: { x: 0, y: 0, width: 800, height: 800 } });
    }
  }
  await b.close();
})();
