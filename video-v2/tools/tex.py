import re,os,hashlib
from PIL import Image,ImageDraw,ImageFont
F=os.path.expanduser("~/.cache/transfusion-video/fonts/")
R=ImageFont.truetype(F+"jbr.ttf",40);B=ImageFont.truetype(F+"jbb.ttf",40)
src=open(os.path.expanduser("~/.t3/projects/blood-transfusion/src/compress/slicer.blood")).read().split("\n")
W=2400; LH=56; CW=R.getlength("0")
red=(255,64,72); dim=(120,110,112); fg=(226,220,216)
KW=set("priv fn let if return while for else pub const match true false in".split())
def code(a,b,name):
    im=Image.new("RGB",(W,(b-a+1)*LH)); d=ImageDraw.Draw(im)
    for i,n in enumerate(range(a,b+1)):
        y=i*LH+42; d.text((150,y),str(n),font=R,fill=(150,60,64),anchor="rs"); x=200; t=src[n-1]
        if t.strip().startswith("//"): d.text((x,y),t,font=R,fill=dim,anchor="ls"); continue
        for m in re.finditer(r'"[^"]*"|\w+|\s+|.',t):
            s=m.group(0); c=fg
            if s in KW: c=red
            elif s[0]=='"': c=(255,190,160)
            elif s[0].isdigit(): c=(255,150,130)
            elif not s[0].isalnum() and s[0]!="_": c=(150,140,140)
            d.text((x,y),s,font=R,fill=c,anchor="ls"); x+=CW*len(s)
    im.save(f"tex/{name}.png"); print(name,im.size)
code(56,83,"code_top"); code(84,155,"code_mid"); code(156,186,"code_low")
fs=[]; 
for n in range(84,156):
    m=re.search(r"fn (\w+)",src[n-1]) if src[n-1].startswith(("priv fn","pub fn")) else None
    if m:
        e=n
        while src[e-1]!="}": e+=1
        fs.append(f"{m.group(1)} {n}-{e}")
mk="// ... [lines 84-155 omitted by transfusion: fn "+", ".join(fs[:3])+", ...] ..."
print(mk)
im=Image.new("RGB",(W,150)); d=ImageDraw.Draw(im); f=ImageFont.truetype(F+"jbb.ttf",46)
d.text((60,60),"// ... [lines 84-155 omitted by transfusion:",font=f,fill=(255,255,255),anchor="ls")
d.text((60,122),"        fn "+", ".join(fs[:2])+", ...] ...",font=f,fill=(255,255,255),anchor="ls"); im.save("tex/marker.png")
# Log lines, the ordinary kind
L=["   Compiling serde v1.0.219","   Compiling syn v2.0.101","npm warn deprecated inflight@1.0.6: This module is not supported","=== RUN   TestLedger/Case193","--- PASS: TestLedger/Case193 (0.01s)","=== RUN   TestLedger/Case194","--- PASS: TestLedger/Case194 (0.01s)","2026-12-28T09:14:02Z INFO  worker: heartbeat ok","2026-12-28T09:14:03Z INFO  worker: heartbeat ok","2026-12-28T09:14:04Z INFO  worker: heartbeat ok","node_modules/lodash/lodash.js:10876","  resolved \"https://registry.npmjs.org/lodash/-/lodash-4.17.21.tgz\"","  integrity sha512-v2kDEe57lecTulaDIuNTPy3Ry4gLGJ6Z1O3vE1krgXZNrsQ","Downloading  47% [=========>          ] 112.4 MB","Downloading  48% [=========>          ] 114.8 MB","Downloading  49% [==========>         ] 117.1 MB","=== RUN   TestLedger/Case195","--- PASS: TestLedger/Case195 (0.01s)","2026-12-28T09:14:05Z INFO  worker: heartbeat ok","2026-12-28T09:14:06Z INFO  worker: heartbeat ok"]
im=Image.new("RGB",(2048,len(L)*72)); d=ImageDraw.Draw(im); f=ImageFont.truetype(F+"jbr.ttf",46)
for i,l in enumerate(L):
    d.text((40,i*72+53),l,font=f,fill=(236,226,222) if "PASS" not in l else (235,120,110),anchor="ls")
im.save("tex/logs.png")
# Vial label: every vial carries the same digest
im=Image.new("RGB",(1024,512),(226,223,216)); d=ImageDraw.Draw(im); h=hashlib.sha256(b"blood transfusion prefix").hexdigest()
k=(14,14,16); d.rectangle((0,0,1023,96),fill=(150,10,18)); d.text((40,72),"PREFIX",font=ImageFont.truetype(F+"jbb.ttf",66),fill=(240,235,230),anchor="ls")
f=ImageFont.truetype(F+"jbb.ttf",92)
for i in range(3): d.text((40,210+i*110)," ".join(h[i*12+j:i*12+j+4] for j in(0,4,8)),font=f,fill=k,anchor="ls")
im.save("tex/vial.png")
