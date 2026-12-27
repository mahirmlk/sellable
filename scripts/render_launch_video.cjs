// SELLABLE / Brass Table Lamp. Run from the repository root with Node and FFmpeg.
// npm install --no-save --package-lock=false @napi-rs/canvas@1.2.1 @fontsource/geist@6.0.1 @fontsource/ibm-plex-mono@6.0.1
// node scripts/render_launch_video.cjs [score.wav]  (defaults to the published film's audio)
// Set PREVIEW to a directory to render a frame sheet instead.
const { createCanvas, GlobalFonts, loadImage, Path2D } = require('@napi-rs/canvas')
const fs = require('node:fs')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { join } = require('node:path')
const { catalog, policy, store } = require('../apps/merchant-console/lib/demo/fixtures.json')
const lamp = catalog.find(item => item.title === 'Brass Table Lamp')
if (lamp.price_paise <= policy.human_approval_threshold_paise) throw Error('Recheck approval story')
const dir = 'docs/media'
const movie = join(dir, 'sellable-launch.mp4')
const out = join(dir, 'lamp-cut.mp4')
const fps = 30, W = 1920, H = 1080
const canvas = createCanvas(W,H)
let c = canvas.getContext('2d'), logo, darkLamp, litLamp
const ink='#1b1917', gray='#716e6a', line='#e6e3df', orange='#ff6008', darkOrange='#d94600', cream='#fff0e5'
for(const [alias,family,weight] of [['book','geist',400],['medium','geist',500],['bold','geist',600],['mono','ibm-plex-mono',500]]) {
  const file = require.resolve('@fontsource/'+family+'/files/'+family+'-latin-'+weight+'-normal.woff2')
  if(!GlobalFonts.registerFromPath(file,alias+'Face')) throw Error(file)
}
const pi=Math.PI, {sin,cos,abs,pow}=Math
const cap=x=>Math.min(1,Math.max(0,x))
const p=(t,a,b)=>cap((t-a)/(b-a))
const ease=(t,a,b)=>1-pow(1-p(t,a,b),4)
const smooth=(t,a,b)=>{const u=p(t,a,b);return u*u*(3-2*u)}
const glide=(t,a,b)=>{const u=p(t,a,b);return u<.5?8*u**4:1-8*(1-u)**4}
const spring=(t,a,d=1)=>{const u=Math.max(0,(t-a)/d);return 1-Math.exp(-7*u)*(cos(11*u)+.45*sin(11*u))}
const mix=(a,b,f)=>a+(b-a)*f
function layer(x,y,s,r,alpha,fn){
  if(alpha<=0||s<=0)return
  c.save(); c.translate(x,y); c.rotate(r); c.scale(s,s); c.globalAlpha*=cap(alpha); fn(); c.restore()
}
function box(x,y,w,h,r,color,border,width=1.5){
  c.beginPath();c.roundRect(x,y,w,h,r)
  paint(color,border,width)
}
function paint(fill,stroke,width){
  if(fill){c.fillStyle=fill;c.fill()}
  if(stroke){c.lineWidth=width;c.strokeStyle=stroke;c.stroke()}
}
function oval(x,y,w,h,fill,stroke,width=1){
  c.beginPath();c.ellipse(x,y,w,h,0,0,2*pi);paint(fill,stroke,width)
}
function dot(x,y,r,color){oval(x,y,r,r,color)}
function path(data,stroke,width=2,fill){
  const shape = new Path2D(data)
  if(fill){c.fillStyle=fill;c.fill(shape)}
  if(stroke){c.lineWidth=width;c.strokeStyle=stroke;c.stroke(shape)}
}
function grad(x,y,X,Y,stops){
  const g=c.createLinearGradient(x,y,X,Y)
  stops.forEach((v,i)=>Array.isArray(v)?g.addColorStop(...v):g.addColorStop(i/(stops.length-1),v))
  return g
}
function glow(x,y,w,h,color){
  layer(x,y,1,0,1,()=>{c.scale(w,h);const g=c.createRadialGradient(0,0,0,0,0,1)
    g.addColorStop(0,color);g.addColorStop(1,color.slice(0,7)+'00');dot(0,0,1,g)})
}
function paper(x,y,w,h,r=34,fill='white'){
  c.save();c.shadowBlur=48;c.shadowOffsetY=20;c.shadowColor='#3621091c'
  box(x,y,w,h,r,fill);c.restore();box(x,y,w,h,r,null,line)
}
function write(str,x,y,size,face='medium',fill=ink,align='left',kern=-.045){
  if(/[0-9]/.test(str)) throw Error('Unexpected digit in '+str)
  c.font=face==='ital'?'italic '+size+'px Georgia':size+'px '+face+'Face'
  c.letterSpacing=size*kern+'px'; c.fillStyle=fill;c.textAlign=align;c.textBaseline='alphabetic'
  c.fillText(str,x,y)
}
const tag=(s,x,y,color=gray,align='left',size=19)=>write(s.toUpperCase(),x,y,size,'mono',color,align,.065)
function rise(str,x,y,size,t,start,face='medium',color=ink,align='left'){
  const u=ease(t,start,start+.76)
  if(!u)return
  c.save();c.beginPath();c.rect(-1000,y-size*1.04,3200,size*1.32);c.clip()
  write(str,x,y+(1-u)*size*1.35,size,face,color,align,face==='ital'?-.055:-.065);c.restore()
}
function brand(x,y,w){c.drawImage(logo,335,218,1542,256,x,y,w,w*256/1542)}
function check(x,y,s,progress,col='white'){
  layer(x,y,s,0,1,()=>{c.setLineDash([65*progress,90]);path('M-21 0 L-6 15 L23 -16',col,6);c.setLineDash([])})
}
function spark(x,y,s,rot=0,color=orange){
  layer(x,y,s,rot,1,()=>{for(let i=0;i<6;i++){c.rotate(pi/6);box(-3,-25,6,50,2,color)}})
}
// Spun brass with narrow reflected strips from the studio lights.
const metal=(x,w)=>grad(x-w,0,x+w,0,['#382215','#a16627','#f6c477','#fff5cc','#b37627','#875017','#e6ac59','#c28837','#68370e','#321d0e','#805624','#f0bd6b','#50330e'])
function turned(y,w,h){
  box(-w,y,w*2,h,Math.min(w,h*.45),metal(0,w))
  oval(0,y+1,w*.95,Math.min(w*.12,h*.18),grad(-w,0,w,0,['#b77d32','#fff3c4','#986324','#553012']))
  box(-w,y,w*2,h,Math.min(w,h*.45),grad(0,y,0,y+h,['#fff8d64a','#78481500','#32160160']))
}
function makeLamp(on){
  const cv=createCanvas(1600,1920),old=c
  c=cv.getContext('2d');c.scale(2.5,2.5);c.translate(320,366)
  turned(298,156,32);turned(289,150,26)
  oval(0,293,150,24,grad(-150,0,150,0,['#7d481d','#e4b970','#fff0b7','#b77727','#75441b','#be8e47']))
  glow(0,289,105,18,'#461d01bd')
  turned(273,53,23);turned(257,32,22);turned(-113,14,381)
  for(let i=0;i<6;i++)turned(243+i*4,18,4)
  turned(-81,33,65);turned(-22,38,9);turned(-13,24,16)
  // Pleated linen on a circular frame. Each fold is projected separately.
  oval(0,-53,270,35,on?'#ffb644':'#94724b')
  oval(0,-52,265,31,on?'#fff3ba':'#d0b891')
  turned(-62,29,53)
  const n=88
  function edge(i,top){
    const a=(i/n-.5)*pi,r=(top?139:271)-(i%2?6:0)
    return [r*sin(a),(top?-320:-54)+(top?13:34)*cos(a)]
  }
  for(let i=0;i<n;i++){
    const a=edge(i,true),b=edge(i+1,true),d=edge(i,false),e=edge(i+1,false)
    const k=i/n, shade=.83+.17*sin(pi*k+.34)-(i%2===0?.105:0)
    const tone=(r,g,b)=>'rgb('+[r,g,b].map(x=>Math.round(x*shade)).join(',')+')'
    c.beginPath();c.moveTo(...a);c.lineTo(...b);c.lineTo(...e);c.lineTo(...d);c.closePath()
    const fill=grad(0,-321,0,-24,on?[tone(245,174,82),tone(255,216,131),tone(255,238,178),tone(255,203,98)]:[tone(238,227,204),tone(254,248,229),tone(242,231,210)])
    paint(fill,fill,.86)
    if(i%2) {c.beginPath();c.moveTo(...a);c.lineTo(...d);paint(null,'#fffad880',1.2)}
  }
  oval(0,-320,139,13,on?'#ffcf7c':'#e4d4b7','#b48e5b',2)
  oval(0,-320,132,9,on?'#fff7d0':'#baa680')
  turned(-339,11,22)
  c.beginPath();c.ellipse(0,-54,269,34,0,0,pi);paint(null,on?'#e5a64f':'#bda179',5)
  const data=c.getImageData(0,0,1600,1920),v=data.data
  let seed=74
  for(let i=0;i<v.length;i+=4)if(v[i+3]){
    seed=(Math.imul(1664525,seed)+1013904223)>>>0
    const y=Math.floor(i/6400),noise=((seed>>>24)/255-.5)*(y<850?15:10)+sin(y*1.7)*2
    for(let j=0;j<3;j++)v[i+j]+=noise
  }
  c.putImageData(data,0,0);c=old;return cv
}
function light(x,y,s,t,on=1,tilt=0){
  layer(x,y,s,tilt,1,()=>{
    glow(24,333,321,47,'#61391136');glow(0,324,193,24,'#2d180bb0')
    layer(0,0,1,0,on,()=>glow(0,-44,466,377,'#ffb9374c'))
    const pull=smooth(t,1,1.21)-ease(t,1.21,1.55)
    layer(91,-69,1,.08*sin(t*5)*Math.exp(-Math.max(t-1.3,0)),1,()=>{
      const len=202+46*pull
      box(-1,0,2,len,0,'#61340e')
      for(let j=len;j>0;j-=9)dot(0,j,3.5,metal(0,4))
      turned(len-3,9,27);dot(0,len+29,12,metal(0,12))
    })
    if(on<1)c.drawImage(darkLamp,-320,-366,640,768)
    layer(0,0,1,0,on,()=>c.drawImage(litLamp,-320,-366,640,768))
  })
}
// Orange fabric cord, also the path from catalog to order.
function cord(points,width=10,progress=1){
  if(progress<=0)return
  const d='M'+points[0]+' C'+points.slice(1).join(' ')
  c.save()
  if(progress<1)c.setLineDash([progress*3200,4000])
  for(const [dy,col,w] of [[5,'#88280118',1.3],[2,'#ba3700',1],[0,orange,.96],[-2,'#ff9a4c',.32]]){
    c.save();c.translate(0,dy*width/10);path(d,col,w*width);c.restore()
  }
  c.restore()
}
function cursor(x,y,t,hit){
  const down=smooth(t,hit-.14,hit)-ease(t,hit,hit+.35)
  const pulse=ease(t,hit,hit+.55)
  if(pulse>0&&pulse<1)oval(x,y,pulse*114,pulse*114,null,'rgba(255,95,0,'+(1-pulse)+')',5)
  layer(x,y,1-.2*down,-.22,1,()=>{
    c.shadowColor='#391a0f40';c.shadowBlur=12;c.shadowOffsetY=6
    path('M0 0 L6 65 L22 49 L34 78 L48 71 L35 44 L59 44 Z','white',4,ink)
  })
}
function avatar(x,y,t,caption){
  layer(x,y,1,0,ease(t,0,.4),()=>{
    spark(0,0,.89,.5*ease(t,0,1));tag(caption,42,7,ink)
  })
}
function intro(t,poster=false){
  const move=glide(t,3.47,4.55),zoom=1-glide(t,.02,1.7)
  const x=1125+40*ease(t,1.2,4)-move*707-517*zoom
  const y=457-109*move-146*zoom
  const s=1.03+zoom*2.85-.41*move
  const on=ease(t,1.19,1.41)
  const off=glide(t,7.42,8.42)
  layer(0,-off*1110,1,0,1,()=>{
    if(zoom<.35)layer(0,0,1,0,1-zoom/.35,()=>cord([[x+90*s,y+310*s],[x+320*s,y+313*s],[1350-472*move,857],[1493-461*move,798],[1670-561*move,725],[1538-605*move,635],[1439-596*move,714],[1317-564*move,812],[1522-235*move,926],[1790,739]],11))
    if(!poster){
      layer(-move*920,0,1,0,1-move,()=>{
        avatar(151,258,t-1.1,'Buyer agent')
        rise('Find me a',130,414,119,t,1.14)
        rise('brass lamp.',130,551,120,t,1.48,'ital',darkOrange)
      })
      layer(421,434,.86+move*.14,-.18*(1-move)-.045,move,()=>{
        paper(-287,-347,574,703,33)
        box(-265,-325,530,506,20,'#fbf9f6')
        tag('Maple & Main',-232,242)
        write(lamp.title,-234,308,49,'medium')
        dot(219,236,7,'#239461')
      })
    }
    light(x,y,s,t,on)
    if(!poster){
      layer(0,0,1,0,move,()=>{
        avatar(843,235,t-4.12,'Seller Agent')
        rise('Hand-spun brass.',816,397,84,t,4.13)
        rise('Warm light.',818,514,105,t,4.39,'ital',darkOrange)
        const q=spring(t,5.4,.99)
        layer(828,622+44*(1-q),1,0,q,()=>{
          box(0,-46,383,77,40,cream)
          check(40,-7,.57,ease(t,5.58,6.1),darkOrange)
          write('Catalog quote ready',76,4,30,'medium',darkOrange)
        })
      })
    }
  })
  if(t>7.43){
    const u=glide(t,7.4,8.45)
    cord([[-90,1040-415*u],[522,1270-782*u],[786,899-256*u],[943,1042-366*u],[1188,1150-412*u],[1484,1160-653*u],[1790,980-651*u]],11)
  }
}
function limit(t){
  const g=glide(t,8.46,9.93),exit=glide(t,11.46,12.35)
  layer(-1680*exit,0,1,0,1,()=>{
    const Y=676-403*g
    cord([[-90,625+135*g],[522,488+500*g],[786,643-156*g],[943,Y],[1188,738-626*g],[1484,507-375*g],[1790,329-52*g]],11)
    layer(0,0,1,0,ease(t,8.3,8.85),()=>{
      c.setLineDash([10,11]);path('M822 455 H1680','#b9b4af',2);c.setLineDash([])
      tag('Approval limit',1149,504)
    })
    layer(943,Y,spring(t,8.32),-.09+.09*g,ease(t,8.32,8.65),()=>{
      dot(0,0,23,orange);dot(0,0,9,'white')
      paper(-128,-160,256,113,24)
      light(-73,-102,.116,t)
      write('Quote',-13,-90,35)
    })
    avatar(149,200,t-8.12,'Selling rules')
    rise('The quote',126,346,105,t,8.21)
    rise('crosses',126,458,105,t,8.56)
    rise('your limit.',128,576,110,t,9.13,'ital',darkOrange)
    const q=spring(t,9.82)
    layer(129,677+50*(1-q),1,0,q,()=>{
      box(0,-40,422,77,39,cream)
      path('M34 -12 V9 M46 -12 V9',darkOrange,5)
      write('Waiting for approval',75,10,31,'medium',darkOrange)
    })
  })
}
const icons=[
  'M-12 -6 L0 -13 L12 -6 V7 L0 14 L-12 7 Z M-12 -6 L0 1 L12 -6 M0 1 V14',
  'M-10 -9 H10 L13 12 H-13 Z M-5 -5 V-10 Q0 -19 5 -10 V-5',
  'M-12 -10 H12 V7 H-5 L-12 13 Z',
  'M-11 1 V-9 L0 -13 L11 -9 V1 Q11 9 0 14 Q-11 9 -11 1',
  'M-7 0 L-2 5 L8 -5',
  'M-14 1 H-7 L-3 -10 L4 12 L8 1 H15'
]
function nav(index){
  brand(-602,-267,198)
  const list=['Products','Orders','AI Sales','Selling Rules','Approvals','Live Activity']
  for(const [i,name] of list.entries()){
    const y=-131+i*69,col=index===i?darkOrange:gray
    if(i===index)box(-615,y-34,272,65,15,cream)
    layer(-581,y,1,0,1,()=>{if(i===4)oval(0,0,13,13,null,col,2);path(icons[i],col,2.3)})
    write(name,-545,y+9,25,'medium',col)
  }
  path('M-315 -322 V322',line,1.5)
}
function approve(t){
  const enter=glide(t,11.46,12.35),leave=glide(t,15.53,16.45)
  const focus=smooth(t,12.41,14.48)*.43,ok=ease(t,14.5,14.81)
  layer(800+1670*(1-enter)-focus*103,454-65*focus-1130*leave,1+focus*.24,.045*(1-enter),1,()=>{
    paper(-665,-321,1330,642,34)
    nav(4)
    write('Approvals',-244,-201,57,'bold')
    tag(store.name,-241,-144)
    box(-243,-86,833,333,24,'#fcfbfa',line)
    light(-109,60,.33,t)
    write(lamp.title,12,-1,42,'medium')
    write('Above your approval limit',13,50,27,'book',gray)
    if(!ok){
      box(13,106,176,72,36,'white',line);write('Reject',101,151,26,'medium',ink,'center')
    }
    box(211-ok*198,106,201+ok*179,72,36,ok?'#18694c':ink)
    if(ok){check(99,142,.53,ok);write('Approved',227,151,27,'medium','white','center')}
    else write('Approve',311,151,26,'medium','white','center')
    const m=glide(t,12.82,14.18),end=glide(t,14.96,15.55)
    cursor(674-324*m+295*end,506-354*m+341*end,t,14.5)
  })
}
function consent(t){
  const enter=glide(t,15.53,16.45),leave=glide(t,19.58,20.49)
  const lock=spring(t,18.17,.75),rip=glide(t,19.43,20.21)
  layer(0,-leave*942,1,0,enter,()=>{
    avatar(147,240,t-16.14,'Buyer consent')
    rise('This lamp.',126,389,110,t,16.07)
    rise('This price.',126,513,110,t,16.49)
    rise('This shop.',126,637,113,t,16.98,'ital',darkOrange)
  })
  layer(1136+370*(1-enter),450+1000*(1-enter)-1080*leave,1,.088+.33*(1-enter)-.05*smooth(t,16.3,19.4),1,()=>{
    paper(-248,-332,496,501,28,'#fffaf3')
    tag('Checkout',-192,-254,ink);spark(180,-264,.74,t)
    light(0,-108,.32,t)
    write(lamp.title,0,64,40,'medium',ink,'center')
    write(store.name,0,111,26,'book',gray,'center')
    layer(70*rip,823*rip,1,.4*rip,1,()=>{
      box(-248,163,496,158,[0,0,28,28],ink)
      c.setLineDash([7,10]);path('M-224 163 H224','#a19b92',2);c.setLineDash([])
      dot(-248,163,21,'white');dot(248,163,21,'white')
      layer(-146,245,.88,0,1,()=>{
        path('M-19 -6 V-26 A19 19 0 0 1 19 -26 V-6',orange,7)
        box(-33,-12,66,50,9,orange)
        check(0,12,.74,lock)
      })
      write(lock?'Consent given':'Awaiting consent',-81,255,32,'medium','white')
    })
  })
}
function settle(t){
  const u=glide(t,19.68,20.43),k=ease(t,20.46,21.28)
  const z=glide(t,22.77,23.66)
  layer(800-337*z,356+824*(1-u)+269*z,1-.865*z,0,1,()=>{
    for(let j=0;j<4;j++){
      const d=p(t,20.46+j*.12,21.88+j*.12)
      if(d>0&&d<1)oval(0,0,105+595*d,105+595*d,null,'rgba(255,113,18,'+.53*(1-d)+')',2+9*(1-d))
    }
    for(let j=0;j<16;j++)layer(0,0,1,j*pi/8,k*(1-z),()=>{
      const v=ease(t,20.57,21.51)
      box(-3,125+95*v,6,59*(1-v)+8,3,orange)
    })
    glow(0,42,232,196,'#ff59002d')
    dot(0,0,124,grad(0,-124,0,124,['#ff9741','#ff5200']))
    check(0,0,2.96,k)
  })
  layer(0,0,1,0,1-z,()=>{
    rise('Payment verified.',800,706,104,t,20.73,'medium',ink,'center')
    layer(800,789,1,0,ease(t,21.04,21.48),()=>tag('Razorpay webhook',0,0,gray,'center',22))
  })
}
function ledger(t){
  const u=glide(t,22.77,23.66),off=glide(t,26.38,27.42)
  layer(800,450+897*(1-u)-1057*off,1-.04*off,0,u,()=>{
    paper(-665,-321,1330,642,34)
    nav(5)
    write('Live Activity',-249,-205,54,'bold')
    layer(507,-221,1,0,1,()=>{light(-81,0,.14,t);tag('Paid',-10,7,'#166a4e')})
    const rows=[['quote.created','Seller Agent'],['approval.requested','Selling Rules'],['consent.used','Buyer consent'],['payment.captured','Razorpay']]
    for(const [i,[name,actor]] of rows.entries()){
      const y=-104+i*104
      const start=23.23+i*.46,d=ease(t,start,start+.49)
      path('M-248 '+(y-46)+' H595',line,1)
      layer(-209,y,1,0,1,()=>{
        if(i<3)box(-1,18,2,68,0,line)
        if(i<3)box(-1,18,2,68*ease(t,start+.14,start+.6),0,orange)
        dot(0,0,17,d?orange:line);check(0,0,.46,d)
      })
      layer(36*(1-d),0,1,0,.21+.79*d,()=>{
        write(name,-162,y+10,30,'mono',ink,'left',-.04)
        write(actor,586,y+10,28,'book',gray,'right')
      })
    }
  })
}
function finale(t){
  const k=glide(t,26.38,27.52)
  const fly=glide(t,27.19,28.1)
  layer(800,425+905*(1-k),.84+.16*k,0,k,()=>{
    const a=-610+fly*1129
    if(fly<.998){
      c.save();c.beginPath();c.rect(-615,-180,Math.max(0,a+615),340);c.clip()
      brand(-535,-105,1070);c.restore()
    }else brand(-535,-105,1070)
    layer(0,0,1,0,1-fly**6,()=>{
      cord([[a-1930,4],[a-1560,-177],[a-860,294],[a-653,86],[a-484,-76],[a-831,-235],[a-830,-61],[a-829,152],[a-431,86],[a,37]],15)
      box(a-16,20,34,34,7,orange)
    })
    rise('Your AI sales floor.',0,200,62,t,27.99,'medium',ink,'center')
  })
}
function reset(){
  c.resetTransform();c.globalAlpha=1;c.scale(W/1600,H/900)
  c.fillStyle='#ffffff';c.fillRect(0,0,1600,900)
  c.lineJoin='round';c.lineCap='round';c.imageSmoothingQuality='high'
}
function frame(t){
  reset()
  if(t<8.42)intro(t)
  if(t>=8.42&&t<12.36)limit(t)
  if(t>=11.46&&t<16.46)approve(t)
  if(t>=15.53&&t<20.5)consent(t)
  if(t>=19.68&&t<23.67)settle(t)
  if(t>=22.77&&t<27.43)ledger(t)
  if(t>=26.38)finale(t)
}
function poster(){
  reset();intro(3.32,true)
  brand(123,145,353)
  write('Who approves',112,374,104,'medium',ink,'left',-.065)
  write('the lamp?',116,502,126,'ital',darkOrange,'left',-.066)
  box(126,607,415,100,50,ink)
  path('M170 639 L170 675 L199 657 Z',null,0,orange)
  write('Watch the film',225,670,37,'medium','white')
}
async function main(){
  logo=await loadImage('apps/merchant-console/public/sellable-logo-dark.png')
  darkLamp=makeLamp(false);litLamp=makeLamp(true)
  poster()
  if(process.env.PREVIEW){
    const pr=process.env.PREVIEW
    fs.writeFileSync(join(pr,'poster.png'),canvas.toBuffer('image/png'))
    const sheet=createCanvas(1680,1890),ctx=sheet.getContext('2d')
    const samples=[.2,1.4,2.9,4.9,6.9,8.8,10.8,12.56,14.23,15.38,16.78,18.97,20.77,22.3,24.1,26.2,27.61,29]
    for(const [i,t] of samples.entries()){
      frame(t);ctx.drawImage(canvas,i%3*560,Math.floor(i/3)*315,560,315)
    }
    fs.writeFileSync(join(pr,'review.jpg'),sheet.toBuffer('image/jpeg',93));return
  }
  fs.writeFileSync(join(dir,'sellable-launch-poster.png'),canvas.toBuffer('image/png'))
  const sound=process.argv[2]?['-af','volume=2.4dB,afade=t=out:st=29:d=1','-c:a','aac','-b:a','224k']:['-c:a','copy']
  const ff=spawn('ffmpeg',['-v','error','-y','-f','rawvideo','-pix_fmt','rgba','-s',W+'x'+H,'-r',String(fps),'-i','-','-i',process.argv[2]||movie,'-map','0:v','-map','1:a','-c:v','libx264','-preset','veryfast','-crf','16','-pix_fmt','yuv420p',...sound,'-t','30','-movflags','+faststart',out],{stdio:['pipe','inherit','inherit']})
  const done=once(ff,'exit')
  for(let n=0;n<fps*30;n++){
    frame(n/fps)
    if(!ff.stdin.write(Buffer.from(canvas.data())))await once(ff.stdin,'drain')
    if(n%150===0)console.log('Rendered',n)
  }
  ff.stdin.end()
  if((await done)[0]!==0)throw Error('Encoding failed')
  fs.renameSync(out,movie)
}
main().catch(e=>{console.error(e);process.exitCode=1})
