import { chromium } from 'playwright';
const b = await chromium.launch({ executablePath: '/usr/bin/google-chrome-stable', args:['--no-sandbox'] });
const ctx = await b.newContext({ viewport: { width: 1400, height: 900 } });
const p = await ctx.newPage();
const tok = await (await fetch('http://127.0.0.1:8000/api/auth/login',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({username:'operator',password:'operator'})})).json();
await p.addInitScript(t => localStorage.setItem('jihad.auth.token.v1', t), tok.token);
await p.goto('http://127.0.0.1:5173/library', { waitUntil: 'networkidle' });
await p.waitForTimeout(900);
// fork a two-stage-ish: use bm21 or any; then force 2 stages
await p.locator('button:has-text("FORK"), a:has-text("FORK")').nth(5).click();
await p.waitForTimeout(1800);
await p.goto('http://127.0.0.1:5173/stage/vehicle/aerodynamics', { waitUntil:'networkidle' });
await p.waitForTimeout(1500);
const info = await p.evaluate(()=>{
  const k='jihad.vehicle.draft.v3'; const d=JSON.parse(localStorage.getItem(k));
  d.missionClass='two-stage';
  const s0=d.stages[0];
  const s1=JSON.parse(JSON.stringify(s0)); s1.index=2; s1.name='upper';
  // make masses different so mass-split != even
  if(s1.propulsion){ s1.propulsion.dry_mass_kg=2; s1.propulsion.propellant_mass_kg=1; }
  d.stages=[s0,s1].map(s=>{const c={...s}; delete c.length_m; delete c.massProperties; delete c.aerodynamics; delete c.thermal; return c;});
  d.aerodynamics=null; d.thermal=null;
  localStorage.setItem(k, JSON.stringify(d));
  return 'stages='+d.stages.length+' mission='+d.missionClass;
});
console.log(info);
const logs=[];
p.on('console', m=>{ const t=m.text(); if(t.includes('FLASHDBG')) logs.push(t.replace('[FLASHDBG ','').replace(']','')); });
await p.reload({ waitUntil:'networkidle' });
await p.waitForTimeout(5000);
console.log('=== FLASHDBG (two-stage length refill) ===');
console.log(logs.join('\n'));
await b.close();
