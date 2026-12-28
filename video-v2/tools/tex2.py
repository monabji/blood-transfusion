# The tower of code: 330 real lines of src/compress/slicer.blood. Kept slabs as pictures, the rest as tiles.
import re,os,struct,numpy as np
from PIL import Image,ImageDraw,ImageFont
O=os.path.expanduser("~/.cache/transfusion-video-v2/tex/"); F=os.path.expanduser("~/.cache/transfusion-video/fonts/"); os.makedirs(O,exist_ok=True)
src=open(os.path.expanduser("~/.t3/projects/blood-transfusion/src/compress/slicer.blood")).read().split("\n")
R=ImageFont.truetype(F+"jbr.ttf",40); B=ImageFont.truetype(F+"jbb.ttf",40); W=2400; LH=56; CW=24
col={"k":(255,58,64),"d":(128,112,112),"f":(234,226,220),"s":(255,190,160),"n":(255,150,130),"p":(158,146,144),"g":(170,52,56)}
KW=set("priv fn let if return while for else pub const match true false in struct enum use namespace is mut".split())
def runs(t):
    if t.strip().startswith("//"): return [(c,"d") for c in t]
    q=[]
    for m in re.finditer(r'"[^"]*"|\w+|\s+|.',t):
        s=m.group(0); c="k" if s in KW else "s" if s[0]=='"' else "n" if s[0].isdigit() else "p" if not s[0].isalnum() and s[0]!="_" else "f"; q+=[(x,c) for x in s]
    return q[:91]
assert abs(R.getlength("0")-CW)<.01
def page(a,b,name,nums=False):
    im=Image.new("RGB",(W,(b-a+1)*LH)); d=ImageDraw.Draw(im); nm=Image.new("RGB",(200,(b-a+1)*LH)); e=ImageDraw.Draw(nm)
    for i,n in enumerate(range(a,b+1)):
        for j,(c,k) in enumerate(runs(src[n-1])):
            if c!=" ": d.text((200+j*CW,i*LH+42),c,font=R,fill=col[k],anchor="ls")
        e.text((150,i*LH+42),str(n),font=B if nums else R,fill=(255,255,255) if nums else col["g"],anchor="rs")
    if nums: nm.save(O+name+"_n.png")
    else: im.paste(nm,(0,0))
    im.save(O+name+".png"); return im
assert src[83]=="}" and src[84]=="" and src[156]=="@overflow(wrap)" and src[155]==""   # whole functions either side of the cut
page(56,84,"keep1",True); page(157,187,"keep2",True)
for k in range(4): page(400+k*36,435+k*36,f"far{k}")
fs=[]
for n in range(85,157):
    m=re.match(r"(?:priv |pub )?fn (\w+)",src[n-1])
    if m: fs.append(f"{m.group(1)} {n}-{next(e for e in range(n,400) if src[e-1]=='}')}")
print(fs); im=Image.new("RGB",(W,150)); d=ImageDraw.Draw(im); f=ImageFont.truetype(F+"jbb.ttf",46)
d.text((60,60),"// ... [lines 85-156 omitted by transfusion:",font=f,fill=(255,255,255),anchor="ls")
d.text((60,122),"        fn "+", ".join(fs[:1])+", ...] ...",font=f,fill=(255,255,255),anchor="ls"); im.save(O+"marker.png")
# Glyph atlas: 32 across, cells of 48 x 112
keys={}; tiles=[]; rng=np.random.default_rng(3); N=330
def key(c,k):
    if (c,k) not in keys: keys[(c,k)]=len(keys)
    return keys[(c,k)]
key(" ","f")
def put(col0,cols,line,c,k): tiles.append((((200+(col0+cols/2)*CW)-W/2)/1000,(120.5-line)*LH/1000,cols*CW/1000,LH/1000,key(c,k)))
for n in list(range(1,56))+list(range(85,157))+list(range(188,N+1)):
    cells=[(" ","f")]*(8)+runs(src[n-1]); s=str(n); 
    for i,c in enumerate(s): cells[6-len(s)+i]=(c,"g")
    cells=(cells+[(" ","f")]*100)[:100]; j=0
    while j<100:
        c,k=cells[j]
        if c==" ":
            e=j
            while e<100 and cells[e][0]==" " and e-j<4: e+=1
            tiles.append((((j+(e-j)/2)*CW+8-W/2)/1000,(120.5-n)*LH/1000,(e-j)*CW/1000,LH/1000,0)); j=e
        else: tiles.append((((j+.5)*CW+8-W/2)/1000,(120.5-n)*LH/1000,CW/1000,LH/1000,key(c,k))); j+=1
AW,AH=32,int(np.ceil(len(keys)/32)); im=Image.new("RGB",(AW*48,AH*112)); d=ImageDraw.Draw(im); f2=ImageFont.truetype(F+"jbr.ttf",80)
for (c,k),i in keys.items():
    if c!=" ": d.text((i%AW*48,i//AW*112+84),c,font=f2,fill=col[k],anchor="ls")
im.save(O+"glyphs.png")
with open(O+"tiles.bin","wb") as f:
    f.write(struct.pack("<I",len(tiles)))
    for x,y,w,h,i in tiles:
        u,v=i%AW,i//AW; f.write(struct.pack("<12f",x,y,w,h,u/AW,(u+1)/AW,1-v/AH,1-(v+1)/AH,1.0 if i else 0.0,*rng.uniform(0,1,3)))
print(len(tiles),"tiles",len(keys),"glyphs",im.size)
