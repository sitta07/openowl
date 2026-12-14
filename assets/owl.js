// OpenOwl logo: the bots' flat-blob style (one solid shape, two white tick eyes), shaped as an owl.
const { chromium } = require('playwright-core');
const fs = require('fs');
const out = process.argv[2];
const ink = '#1f1f23', beak = '#f59e0b';
const owl = (s) => `
<svg xmlns="http://www.w3.org/2000/svg" width="${s}" height="${s}" viewBox="0 0 640 640">
  <rect width="640" height="640" fill="#ffffff"/>
  <!-- body: a wide egg with two short feather tufts angled outwards -->
  <path d="M160 215 L150 135 L245 180 Q320 160 395 180 L490 135 L480 215
           Q535 320 505 430 Q470 540 320 540 Q170 540 135 430 Q105 320 160 215 Z" fill="${ink}"/>
  <!-- facial disc: the owl's two big eye rings -->
  <circle cx="250" cy="290" r="72" fill="#3a3a42"/>
  <circle cx="390" cy="290" r="72" fill="#3a3a42"/>
  <g fill="#fff">
    <rect x="238" y="252" width="26" height="74" rx="13" transform="rotate(14 251 289)"/>
    <rect x="378" y="252" width="26" height="74" rx="13" transform="rotate(14 391 289)"/>
  </g>
  <path d="M300 345 L340 345 L320 385 Z" fill="${beak}"/>
  <!-- wings and feet -->
  <path d="M160 360 Q185 450 245 500" stroke="#3a3a42" stroke-width="16" fill="none" stroke-linecap="round"/>
  <path d="M480 360 Q455 450 395 500" stroke="#3a3a42" stroke-width="16" fill="none" stroke-linecap="round"/>
  <g fill="${beak}"><rect x="262" y="528" width="40" height="22" rx="11"/><rect x="338" y="528" width="40" height="22" rx="11"/></g>
</svg>`;
(async () => {
  fs.writeFileSync(`${out}/openowl.svg`, owl(640));
  const b = await chromium.launch({ channel: 'chrome', headless: true });
  const p = await b.newPage({ viewport: { width: 640, height: 640 } });
  await p.setContent(`<html><body style="margin:0">${owl(640)}</body></html>`);
  await p.screenshot({ path: `${out}/openowl.png` });
  await b.close();
})();
