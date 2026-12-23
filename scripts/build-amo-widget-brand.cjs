// Render the approved ATS SVG/font into the four amoCRM integration logos.
// Requires tests/native Playwright dependencies and local Chromium; no network.
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('../tests/native/node_modules/playwright');
const root=path.resolve(__dirname,'..');
(async()=>{
 const browser=await chromium.launch({executablePath:'/usr/bin/chromium',headless:true,args:['--no-sandbox']});
 try{
  const page=await browser.newPage({deviceScaleFactor:1});
  const svg=fs.readFileSync(path.join(root,'frontend/src/assets/rats-logo.svg'),'utf8');
  const font=fs.readFileSync(path.join(root,'amo-widget/fonts/onest.ttf')).toString('base64');
  for(const [name,width,height,markSize,withText] of [['icon',64,64,42,false],['logo_small',108,108,74,false],['logo',130,100,70,false],['logo_main',400,272,112,true]]){
   await page.setViewportSize({width,height});
   await page.setContent(`<style>@font-face{font-family:Onest;src:url(data:font/ttf;base64,${font})}*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;background:transparent}main{width:100%;height:100%;background:#061726;border:1px solid #1e3c50;border-radius:${Math.round(Math.min(width,height)*.18)}px;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:14px;color:#eef8ff;font-family:Onest,Arial}svg{display:block;width:${markSize}px;height:${markSize}px}strong{font-size:44px;font-weight:800;letter-spacing:-1.3px}small{font-size:20px;font-weight:600;letter-spacing:1px;color:#8eabc2}</style><main>${svg}${withText?'<strong>RATS <small>ATS</small></strong>':''}</main>`);
   await page.evaluate(()=>document.fonts.ready);
   await page.screenshot({path:path.join(root,'amo-widget/images',name+'.png'),omitBackground:true});
  }
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
