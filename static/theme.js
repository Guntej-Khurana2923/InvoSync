// Light or dark. Runs before the page is drawn, so there is no flash of the wrong colours. Follows the computer until a person chooses.
(()=>{const root=document.documentElement,saved=()=>{try{return localStorage.getItem('theme')}catch{return null}},dark=matchMedia('(prefers-color-scheme:dark)');
 const set=x=>{root.dataset.theme=x;document.querySelectorAll('[data-theme-toggle]').forEach(b=>b.setAttribute('aria-pressed',x=='dark'))};set(saved()||(dark.matches?'dark':'light'));
 dark.addEventListener('change',e=>{if(!saved())set(e.matches?'dark':'light')});addEventListener('DOMContentLoaded',()=>set(root.dataset.theme));
 document.addEventListener('click',e=>{const b=e.target.closest('[data-theme-toggle]');if(!b)return;const x=root.dataset.theme=='dark'?'light':'dark';try{localStorage.setItem('theme',x)}catch{}
  if(!document.startViewTransition||matchMedia('(prefers-reduced-motion:reduce)').matches)return set(x);
  // the new colours open out in a circle from the switch
  const r=b.getBoundingClientRect(),cx=r.left+r.width/2,cy=r.top+r.height/2,far=Math.hypot(Math.max(cx,innerWidth-cx),Math.max(cy,innerHeight-cy));document.startViewTransition(()=>set(x)).ready.then(()=>root.animate({clipPath:[`circle(0 at ${cx}px ${cy}px)`,`circle(${far}px at ${cx}px ${cy}px)`]},{duration:420,easing:'cubic-bezier(.4,0,.2,1)',pseudoElement:'::view-transition-new(root)'})).catch(()=>{})})})();
