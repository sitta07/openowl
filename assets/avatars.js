// Draws the four bot avatars as SVG and renders 640x640 PNGs with Chrome.
const { chromium } = require('playwright-core');
const eyes = (x, y, s = 1, rot = 18) => (s *= 1.9,  `
  <g transform="translate(${x} ${y}) rotate(${rot}) scale(${s})" fill="#fff">
    <rect x="-34" y="-34" width="20" height="58" rx="10"/><rect x="14" y="-40" width="20" height="58" rx="10"/>
  </g>`);
const shapes = {
  news:   { color: '#8b5cf6', body: c => `<circle cx="320" cy="335" r="230" fill="${c}"/>`, eyes: eyes(400, 230) },
  radar:  { color: '#3b82f6', body: c => `<path d="M320 70 C 390 190 520 300 520 400 A 200 200 0 0 1 120 400 C 120 300 250 190 320 70 Z" fill="${c}"/>`, eyes: eyes(300, 400, 1, -18) },
  market: { color: '#22c55e', body: c => `<path d="M190 470 A 110 110 0 0 1 150 270 A 120 120 0 0 1 300 170 A 130 130 0 0 1 480 220 A 115 115 0 0 1 470 470 Z" fill="${c}"/>`, eyes: eyes(360, 340, 1.1, 14) },
  english:{ color: '#f97316', body: c => `<ellipse cx="320" cy="345" rx="200" ry="240" fill="${c}"/>`, eyes: eyes(370, 230, 0.9, 10) },
};
(async () => {
  const b = await chromium.launch({ channel: 'chrome', headless: true });
  const p = await b.newPage({ viewport: { width: 640, height: 640 } });
  for (const [k, s] of Object.entries(shapes)) {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="640" height="640" viewBox="0 0 640 640"><rect width="640" height="640" fill="#ffffff"/><g transform="translate(320 330) scale(1.06) translate(-320 -330)">${s.body(s.color)}${s.eyes}</g></svg>`;
    require('fs').writeFileSync(`${process.argv[2]}/${k}.svg`, svg);
    await p.setContent(`<html><body style="margin:0">${svg}</body></html>`);
    await p.screenshot({ path: `${process.argv[2]}/${k}.png`, clip: { x: 0, y: 0, width: 640, height: 640 } });
  }
  await b.close();
})();
