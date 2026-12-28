# Raster + distance field + arrival time of the engraved title. Writes sim/title.bin (f32 depth, f32 arrival)
import numpy as np,struct
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont
from PIL import Image,ImageDraw,ImageFont
from scipy import ndimage as nd
from skimage.graph import MCP_Geometric
import os
f="fonts/lcc.ttf"
if not os.path.exists(f):
    t=TTFont("fonts/LibreCaslonCondensed%5Bwght%5D.ttf"); instantiateVariableFont(t,{"wght":600}).save(f)
W,H=1920,1080; S=3; U=200 # px per unit
im=Image.new("L",(W*S,H*S),0); d=ImageDraw.Draw(im)
def line(txt,width,top,track):
    # fit by width
    size=2200
    while True:
        F=ImageFont.truetype(f,size); w=sum(F.getlength(c) for c in txt)+track*size*(len(txt)-1)
        if w<=width*S: break
        size-=4
    b=F.getbbox("O"); capt=F.getbbox("T"); caph=capt[3]-capt[1]
    x=(W*S-w)/2; y=top*S-capt[1]; pos=[]
    for c in txt:
        d.text((x,y),c,font=F,fill=255); cw=F.getlength(c); pos.append((x/S,(x+cw)/S)); x+=cw+track*size
    return pos,top+caph/S
p1,b1=line("BLOOD",1190,225,0.0)
p2,b2=line("TRANSFUSION",1180,b1+105,0.03)
print(b1,b2,p1,p2)
A=np.asarray(im,np.float32)/255
rng=np.random.default_rng(7)
letters=A.copy()
# Feed grooves: down from the top edge into BLOOD, on through into TRANSFUSION
g=Image.new("L",(W*S,H*S),0); gd=ImageDraw.Draw(g); src=[]
def col(img,x,y0,y1):
    c=np.asarray(img)[int(y0*S):int(y1*S),int(x*S)]; return c
def groove(x,y0,y1,w):
    ys=np.linspace(y0,y1,60); ph=rng.uniform(0,6)
    pts=[((x+5*np.sin((y-y0)*0.028+ph)*min(1,(y-y0)/40)*min(1,(y1-y)/40))*S,y*S) for y in ys]
    gd.line(pts,fill=255,width=int(w*S),joint="curve")
L=letters>0.5
def topink(x,y0,y1):
    c=np.nonzero(L[int(y0*S):int(y1*S),int(x*S)])[0]; return (y0+c[0]/S,y0+c[-1]/S) if len(c) else None
for a,b in p1:
    x=a+(b-a)*0.36
    t=topink(x,215,b1+10); groove(x,-4,t[0]+8,6.5); src.append((3,int(x)))
for i,(a,b) in enumerate(p2):
    best=None
    for q in np.linspace(0.15,0.85,41):
        x=a+(b-a)*q; t2=topink(x,b1+60,b2+10); t1=topink(x,140,b1+12)
        if t1 and t2 and t1[1]>b1-10 and (best is None or t2[0]<best[2]-1): best=(x,t1[1],t2[0])
    if not best:
        c=[(topink(a+(b-a)*q,215,b1+12),a+(b-a)*q) for q in np.linspace(.2,.8,31)]; c=[(z[0][1],z[1]) for z in c if z[0]]
        if c: y,x=max(c); best=(x,y,topink(x,b1+60,b2+10)[0])
    if best: groove(best[0],best[1]-8,best[2]+8,5.5)
    else: print("no feed",i)
M=np.maximum(np.asarray(im),np.asarray(g))
Mg=np.asarray(g.resize((W,H),Image.LANCZOS),np.float32)/255
def sdf(m):
    m=m>127; s=nd.distance_transform_edt(m)-nd.distance_transform_edt(~m); s=nd.zoom(s,1/S,order=1)[:H,:W]/S; return s.astype(np.float32)
sd=sdf(M)
cost=np.where(sd>-0.5,1.0,1e6)
isg=nd.gaussian_filter((np.asarray(im.resize((W,H)),np.float32)<100).astype(np.float32),1.5)
n=nd.gaussian_filter(rng.standard_normal((H,W)),9); n/=n.std()
n2=nd.gaussian_filter(rng.standard_normal((H,W)),30); n2/=n2.std()
speed=np.where(isg>0.5,1150.,250.)*np.exp(0.18*n+0.22*n2)*np.clip(0.35+sd/5,0.35,1)
cost=np.where(sd>-0.7,1/speed,50.0)
m=MCP_Geometric(cost,fully_connected=True)
T,_=m.find_costs([(2,x) for _,x in src],max_step_cost=20) if False else m.find_costs([(2,x) for _,x in src])
T=np.where(sd>-0.7,T,99)
for k in range(3):
    w=(sd>-0.7).astype(float); T=np.where(sd>-0.7,nd.gaussian_filter(np.where(w>0,T,0),1.2)/np.maximum(nd.gaussian_filter(w,1.2),1e-3),99)
# Liquid held by its own skin: -lap(u)=1 inside the cut, zero at the wall.
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve
ins=sd>0; idx=-np.ones((H,W),int); idx[ins]=np.arange(ins.sum()); yy,xx=np.nonzero(ins); me=idx[ins]
R=[me];C_=[me];V=[np.full(len(me),4.0)]
for dy,dx in((1,0),(-1,0),(0,1),(0,-1)):
    q=idx[np.clip(yy+dy,0,H-1),np.clip(xx+dx,0,W-1)]; ok=q>=0; R.append(me[ok]);C_.append(q[ok]);V.append(np.full(ok.sum(),-1.0))
u=np.zeros((H,W)); u[ins]=spsolve(coo_matrix((np.concatenate(V),(np.concatenate(R),np.concatenate(C_)))).tocsr(),np.ones(len(me)))
u=nd.gaussian_filter(np.sqrt(np.maximum(u,0)),1.6); print("dome",u.max())
sd=nd.gaussian_filter(sd,0.8)
print("arrival max",T[sd>0].max(), np.percentile(T[sd>0],[50,90,99]))
open("sim/title.bin","wb").write(struct.pack("<II",W,H)+sd.astype("<f4").tobytes()+T.astype("<f4").tobytes()+u.astype("<f4").tobytes())
Image.fromarray(np.uint8(np.where(sd>0,60+195*np.clip(T/3.5,0,1),0))).save("dn/title_t.png")
