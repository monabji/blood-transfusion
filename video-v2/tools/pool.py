# The last shot: a black pool, and the name rising out of it. On the last beat the blood comes for the lens.
# pool.py out_dir frames...   (60 pictures a second). Letters go to out_dir, the pool's skin to out_dir_p.
import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from goo import *
from concurrent.futures import ThreadPoolExecutor
U=220; W,H=1700,900
word=Word([("BLOOD",1240,60,0.0),("TRANSFUSION",1230,498,0.03)],W,H,U,soft=1.2)
LOW=word.boxes[5][4]; TOP=word.boxes[0][3]; MIDB=word.boxes[0][4]
REST=-LOW+.035; UP=(.50,2.72)
BEATS=[2.75,3.75,4.75,5.75,6.75]; LUNGE=7.72
def lift(t):
    u=sat((t-UP[0])/(UP[1]-UP[0])); e=u*u*(3-2*u); e=.35*u**.8*0+e
    return -TOP-.30+(REST+TOP+.30)*e+.035*np.exp(-max(t-UP[1],0)*3)*np.sin(max(t-UP[1],0)*7)
def noise(p,t,a=2.3):
    return (torch.sin(p[:,0]*a+1.7*torch.sin(p[:,1]*a*.8+t))*torch.cos(p[:,1]*a*1.1-t*.8+torch.sin(p[:,2]*a+t*.6))+.5*torch.sin(p[:,2]*a*2.1+t*1.3+2*torch.sin(p[:,0]*a*1.7-t)))
def smT(x,a,b): u=((x-a)/(b-a)).clamp(0,1); return u*u*(3-2*u)
# Where liquid can hang: undersides of the letters, and what each one hangs over.
def lips():
    r=np.random.default_rng(9); L=[]; ys=np.arange(TOP+.05,LOW-.05,-.012)
    for x in np.arange(-2.86,2.86,.052):
        x=x+r.uniform(-.018,.018); ink=np.array([word.look(x,y)<-.006 for y in ys]); e=np.nonzero(ink[:-1]&~ink[1:])[0]
        for i in e:
            j=np.nonzero(ink[i+2:])[0]; d=ys[i+2+j[0]] if len(j) else None
            if d is None and ys[i]<LOW+.10: continue
            if d is not None and ys[i]-d<.10: continue
            L.append((x,ys[i]+.03,d,r.uniform(0,1),r.uniform(0,1),r.uniform(-.05,.05)))
    return L
LIP=[l for l in lips()]
G=9.0
def streams(t):
    """Sheets, ropes and drops coming off the letters. Also says what lands on the pool."""
    y0=lift(t); S=[]; hit=[]
    for k,(x,a,b,p,q,z) in enumerate(LIP):
        if p>.62: continue
        ya=a+y0; yb=max((b+y0-.03) if b is not None else 0.0,0.0)
        if ya<.06: continue
        # Since this lip left the pool.
        tt=np.linspace(UP[0],UP[1],160); c=np.interp(.06-a,[lift(v) for v in tt],tt) if -TOP<a else UP[0]; s=t-c
        if s<0: continue
        run=.9+1.5*q; flow=np.exp(-s/(.55+.5*q))*(1-smooth(s,run*.7,run))
        R=(.022+.050*p*1.6)*(.25+.75*flow)
        fall=min(ya-yb,.5*G*s*s+.02); L=ya-yb; w=np.linspace(0,1,max(8,int(fall/.035)))
        if s<run and fall>.03:
            yy=ya-w*fall; v=np.sqrt(.25+2*G*.12*w*fall); r=R/np.sqrt(v/.5)*(1+.34*np.sin(yy*26+t*34+k)*w+.2*np.sin(yy*61+t*50+k*3)*w)
            r=r*(1+1.2*np.exp(-((1-w)*fall/.035)**2)*(fall<L-.02)); thin=1-smooth(s,run*.55,run)*(np.sin(w*np.pi)**.5); r=np.maximum(r*thin-.004*(1-thin),-.03)
            S.append(strand(np.stack([x+.02*np.sin(yy*7+k+t*3)*w,yy,z+.015*np.sin(yy*9+k*2)*w],1),r))
            if b is None and fall>=L-.02 and flow>.12: hit.append((x,z,.55*flow))
        # Afterwards it only drips.
        if s>run*.8 and q<.42:
            per=.62+1.7*p; u=(s-run*.8+q*per*3)%per; n=int((s-run*.8+q*per*3)/per); grow=min(u/(per*.55),1.0); rad=.020+.018*((k*7+n*3)%5)/5
            if u<per*.55: S.append(strand([[x,ya,z],[x,ya-.05*grow-.02,z]],[.016,rad*grow]))
            else:
                f=u-per*.55; yd=ya-.06-.5*G*f*f
                if yd>yb+.01: S.append(strand([[x,yd+.022+.05*min(f*5,1),z],[x,yd,z]],[.004,rad]))
                elif b is None and yd>yb-.12: hit.append((x,z,1.1))
    return S,hit
def letters(t):
    y0=lift(t); beat=sum(.011*np.exp(-(t-b)*6)*np.sin(min((t-b)*14,np.pi/2)) for b in BEATS if t>b)
    tt=np.linspace(UP[0]-.05,UP[1],200); yy=np.array([lift(v) for v in tt])
    def f(p):
        x,y,z=p[:,0],p[:,1]-y0,p[:,2]; L=word.at(x,y)
        # Time since this height cleared the surface: fresh skin runs, old skin only shivers.
        s=(-y0*0+t-T(np.interp(-np.linspace(LOW-.2,TOP+.2,400),yy,tt))[((y-LOW+.2)/(TOP-LOW+.4)*399).long().clamp(0,399)]).clamp_min(0)
        wet=torch.exp(-s/.85); col=torch.sin(x*23+2*torch.sin(x*9)+1.5*torch.sin(y*2.3+t*2))
        run=torch.sin(y*7+t*13+col*2.2+4*torch.sin(x*13))
        o=wet*(.012+.020*(col*.5+.5)*(run*.5+.5))+(.0035+.010*wet)*noise(torch.stack([x*1.4,y*.7+t*.9,z],1),t)+beat
        r=.125; D_=.170+.5*wet*.05
        qx=L-o+r; qz=z.abs()-o*.8-(D_-r)
        return ((qx.clamp_min(0)**2+qz.clamp_min(0)**2+1e-9).sqrt()+torch.maximum(qx,qz).clamp_max(0)-r)*.9
    return f
# ---------------------------------------------------------------- the pool
NX,NZ=760,560; X=np.linspace(-7.6,7.6,NX); Z=np.linspace(-6.0,5.2,NZ); DX=X[1]-X[0]; DZ=Z[1]-Z[0]
gx,gz=torch.meshgrid(T(X),T(Z),indexing="ij")
edge=torch.minimum(torch.minimum(gx+7.6,7.6-gx)/1.6,torch.minimum(gz+6.0,5.2-gz)/1.6).clamp(0,1); SPONGE=1-.10*(1-edge)**2
def section(t):
    """The letters where the surface cuts them: distance to that line of ink, in the plane of the pool."""
    y=-lift(t); L=word.at(T(X),torch.full((NX,),float(y),device=D)) if LOW-.3<y<TOP+.4 else torch.full((NX,),1.0,device=D)
    ink=torch.nonzero(L<0).flatten(); 
    if not len(ink): return None
    a=T(X)[ink]; d=(gx[:,:1]-a[None]).abs().amin(1)[:,None]; return ((d**2+(gz.abs()-.16).clamp_min(0)**2)+1e-6).sqrt()
def bulge(t):
    b=smooth(t,.30,.78)*(1-smooth(t,.80,1.10))
    if b<=0: return 0.
    prof=torch.exp(-((gx.abs()-2.55).clamp_min(0)/.35)**2)*(.72+.28*torch.sin(gx*5.2+1.2))
    return .34*b*prof*torch.exp(-(gz/.46)**2)
class Pool:
    def __init__(s): s.h=torch.zeros(NX,NZ,device=D); s.v=torch.zeros(NX,NZ,device=D); s.f=0; s.rng=np.random.default_rng(4)
    def drop(s,x,z,a,r): s.v-=a*torch.exp(-((gx-x)**2+(gz-z)**2)/(r*r))
    def step(s):
        t=s.f/60; sub=10; dt=1/60/sub; c2=1.55**2
        if s.f==9: s.drop(.0,.15,5.0,.10)
        _,hit=streams(t)
        for x,z,a in hit: s.drop(x+s.rng.uniform(-.03,.03),z+s.rng.uniform(-.05,.05),a*3.0,.055)
        d=section(t); moving=max(0.,(lift(t+.01)-lift(t))/.01)
        if d is not None and moving>.05: s.v+=moving*(.9*torch.exp(-(d/.10)**2)*(1+.8*torch.sin(gx*31+t*41))*.55-.35*torch.exp(-((d-.22)/.12)**2))
        for b in BEATS:
            if abs(t-b)<.009 and d is not None: s.v+=3.4*torch.exp(-((d-.10)/.13)**2)
        for _ in range(sub):
            p=torch.nn.functional.pad(s.h[None,None],(1,1,1,1),mode="replicate")[0,0]
            lap=(p[2:,1:-1]+p[:-2,1:-1]-2*s.h)/DX**2+(p[1:-1,2:]+p[1:-1,:-2]-2*s.h)/DZ**2
            s.v=(s.v+dt*c2*lap)*.9988*SPONGE; s.h=s.h+dt*s.v
        # Small ripples die first.
        k=torch.nn.functional.avg_pool2d(torch.nn.functional.pad(s.h[None,None],(1,1,1,1),mode="replicate"),3,1)[0,0]; s.h=.93*s.h+.07*k; s.f+=1
    def skin(s,t):
        h=s.h.clamp(-.25,.35)+bulge(t); d=section(t)
        if d is not None: h=h+.075*torch.exp(-d/.07)+.02*torch.exp(-d/.25)
        h=h*edge
        gxh=torch.gradient(h,spacing=float(DX),dim=0)[0]; gzh=torch.gradient(h,spacing=float(DZ),dim=1)[0]
        n=torch.stack([-gxh,torch.ones_like(h),-gzh],-1); n=n/n.norm(dim=-1,keepdim=True)
        P=torch.stack([gx,h,gz],-1).reshape(-1,3); N=n.reshape(-1,3)
        far=T([[-90,0,-90],[90,0,-90],[90,0,90],[-90,0,90]]); a=P
        i=torch.arange(NX*NZ,device=D).reshape(NX,NZ); q=[i[:-1,:-1],i[:-1,1:],i[1:,1:],i[1:,:-1]]; F=torch.cat([torch.stack([q[0],q[1],q[2]],-1).reshape(-1,3),torch.stack([q[0],q[2],q[3]],-1).reshape(-1,3)])
        # Out to the dark in four aprons.
        x0,x1,z0,z1=X[0],X[-1],Z[0],Z[-1]; ap=[(-90,x0,-90,90),(x1,90,-90,90),(x0,x1,-90,z0),(x0,x1,z1,90)]; b=NX*NZ; PP=[];FF=[]
        for k,(l,r_,m,n_) in enumerate(ap): PP+=[[l,0,m],[l,0,n_],[r_,0,n_],[r_,0,m]]; FF+=[[b+4*k,b+4*k+1,b+4*k+2],[b+4*k,b+4*k+2,b+4*k+3]]
        return torch.cat([P,T(PP)]),torch.cat([N,T([[0,1,0]]*16)]),torch.cat([F,torch.as_tensor(FF,device=D)])
# ---------------------------------------------------------------- the lunge
EYE=np.array([.10,1.72,8.12])
def bez(p,s): a,b,c,d=(np.asarray(q,np.float64)[None] for q in p); s=s[:,None]; return a*(1-s)**3+3*b*s*(1-s)**2+3*c*s*s*(1-s)+d*s**3
def lunge(t):
    u=t-LUNGE; L=[]
    if u<=0: return L
    r=np.random.default_rng(21)
    for i in range(28):
        a=(i%14-6.5)*.31+r.uniform(-.15,.15); late=.07*(i>=14)+r.uniform(0,.05); h=1-np.exp(-max(u-late,0)*12.0); 
        if h<.03: continue
        zb=r.uniform(3.2,4.9); th=i*2.39996; rr=.20+.42*r.uniform(0,1); end=EYE+np.array([np.cos(th)*rr*1.7,np.sin(th)*rr,-.34])
        P0=(a*1.9,-.15,zb); P1=(a*2.1,.7+r.uniform(-.2,.7),zb-.2); P2=(a*.8+end[0]*.3,end[1]+r.uniform(-.1,.8),zb+1.1); n=46; s=np.linspace(0,h,n); C=bez((P0,P1,P2,end),s); q=s/h
        d=np.gradient(C,axis=0); d/=np.linalg.norm(d,axis=1,keepdims=True)+1e-9; A=np.cross(d,[.13,.27,.95]); A/=np.linalg.norm(A,axis=1,keepdims=True)+1e-9; B=np.cross(d,A)
        R=(.085+.075*r.uniform(0,1))*(.22+.78*(1-q)**.5)*(1+2.2*smooth(u,.20,.42)); L.append(strand(C,R*.66))
        for j in range(3): f=j*2.094+s*8; L.append(strand(C+A*(np.cos(f)*R*.62)[:,None]+B*(np.sin(f)*R*.62)[:,None],R*.45))
        for j in range(4):
            f=j*np.pi/2+i; e=A[-1]*np.cos(f)+B[-1]*np.sin(f); w=np.linspace(0,1,14); l=(.85+.35*np.sin(i*5+j*3))*min(h*1.3,1)
            L.append(strand(C[-1]+d[-1]*(w*l)[:,None]+e*(np.sin(w*2.7)*l*.46)[:,None],R[-3]*.75*(1-w)**.7+.007))
    return L
def swell(t):
    u=t-LUNGE
    if u<=0: return None
    c=np.array([0,-.2,4.1])+(EYE-np.array([0,-.2,4.1]))*smooth(u,.10,.44)*.80; R=.95*out(u,0,.30)*smooth(u,0,.2)
    def f(p):
        q=(p-T(c))/T([1.45,.95,1.0]); d=q.norm(dim=1); return ((d-R-.10*noise(p*1.4,t*6))*.7).clamp_max(1.5)
    return f
body=Goo((-3.35,-.45,-.75),(3.35,3.0,.75),.0125,k=.022); front=Goo((-4.2,-.35,2.2),(4.2,3.9,8.0),.026,k=.045)
def build(f):
    t=f/60; S,_=streams(t); lf=letters(t); y=lift(t); M=body.mesh(S,lambda p:[lf(p)],2.2) if y+TOP>-.4 else None
    if t>LUNGE:
        sw=swell(t); M2=front.mesh(lunge(t),lambda p:[sw(p)],2.0)
        if M2: M=(torch.cat([M[0],M2[0]]),torch.cat([M[1],M2[1]]),torch.cat([M[2],M2[2]+len(M[0])]))
    return M
if __name__=="__main__":
    o=sys.argv[1]; op=o.rstrip("/")+"_p"; os.makedirs(o,exist_ok=True); os.makedirs(op,exist_ok=True); io=ThreadPoolExecutor(4); J=[]; pool=Pool(); import time
    todo=sorted(map(int,sys.argv[2:])); ck=o.rstrip("/")+"_state.pt"
    if os.path.exists(ck):   # carry the water on from the last batch
        q=torch.load(ck,weights_only=False)
        if q["f"]<=todo[0]: pool.h,pool.v,pool.f,pool.rng=q["h"],q["v"],q["f"],q["rng"]
    for f in todo:
        z=time.time()
        while pool.f<f: pool.step()
        a=time.time(); J.append(io.submit(save,f"{op}/{f}.mesh",pool.skin(f/60))); M=build(f); J.append(io.submit(save,f"{o}/{f}.mesh",M)); print(f,None if M is None else len(M[2]),round(a-z,2),round(time.time()-a,2),flush=True)
    torch.save(dict(h=pool.h,v=pool.v,f=pool.f,rng=pool.rng),ck); [j.result() for j in J]
