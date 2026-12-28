# The title: blood hunts its way in from every edge, knots itself into a mass, and tears open into the name.
# creature.py out_dir frames...   (60 pictures a second, picture n is n/60 s into the shot)
import sys,os; sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
from goo import *
from concurrent.futures import ThreadPoolExecutor
U=220; W,H=2288,1232
word=Word([("BLOOD",1240,250,0.0),("TRANSFUSION",1230,700,0.03)],W,H,U,soft=1.2)
wallE,wallH=web(W,H,U,0.52,11)
BURST=3.30
r=np.random.default_rng(5)
# start, two bends, end near the middle; thickness; when it strikes, and how far each strike carries it
A=[ # x0 y0 z0        bend1             bend2            end             r    strikes
 ((-5.6,-.55,.5),(-2.5,.35,.75),(-1.1,-.35,.5),(-.1,-.05,.1),.150,[(.10,.58),(.50,.13),(.96,.09),(1.42,.08),(2.02,.12)]),
 ((5.6,1.3,.2),(2.7,.25,.45),(1.2,.55,.3),(.15,.1,.1),.135,[(.46,.50),(1.02,.15),(1.62,.13),(2.08,.22)]),
 ((1.6,-3.6,.3),(1.3,-1.3,.3),(.5,-.95,.4),(.0,-.15,.1),.125,[(.80,.55),(1.30,.18),(1.92,.27)]),
 ((-2.3,3.6,-.1),(-1.5,1.35,.1),(-.9,.75,.2),(-.1,.15,0),.130,[(1.02,.58),(1.50,.17),(2.05,.25)]),
 ((5.6,-1.9,.1),(2.6,-1.0,-.1),(1.4,-.25,-.1),(.2,-.1,-.1),.120,[(1.18,.55),(1.62,.20),(2.10,.25)]),
 ((-5.6,2.2,-.4),(-2.8,1.0,-.3),(-1.5,.25,-.2),(-.2,.1,-.1),.120,[(1.30,.60),(1.78,.40)]),
 ((-1.2,-3.6,.7),(-.9,-1.4,.7),(-.55,-.7,.5),(-.05,-.2,.2),.110,[(1.42,.62),(1.88,.38)]),
 ((2.9,3.6,-.4),(1.9,1.4,-.3),(.8,1.0,-.1),(.1,.2,0),.115,[(1.50,.62),(1.96,.38)]),
 ((-5.6,-2.2,-.5),(-2.8,-1.1,-.5),(-1.4,-.8,-.3),(-.15,-.1,-.1),.105,[(1.58,.64),(2.04,.36)]),
 ((.3,3.6,.6),(.2,1.7,.5),(.35,.8,.4),(.0,.2,.2),.100,[(1.68,.66),(2.10,.34)]),
 ((5.6,.1,-.6),(3.1,.5,-.6),(1.5,.0,-.4),(.2,.0,-.2),.105,[(1.74,.66),(2.14,.34)]),
 ((-3.6,-3.6,.4),(-2.0,-1.5,.2),(-1.0,-.35,.0),(-.1,.0,.0),.095,[(1.82,.68),(2.16,.32)]),
 ((3.6,-3.6,-.2),(2.2,-1.7,-.2),(.9,-.5,-.1),(.1,-.05,.0),.095,[(1.88,.68),(2.20,.32)]),
]
def bez(p,s): a,b,c,d=(np.asarray(q,np.float64)[None] for q in p); s=s[:,None]; return a*(1-s)**3+3*b*s*(1-s)**2+3*c*s*s*(1-s)+d*s**3
def strike(t,at,amt):  # snaps out past its mark, sags back a little
    u=t-at
    if u<=0: return 0.
    return amt*(1-np.exp(-u*24)*np.cos(u*19))
def head(i,t):
    h=sum(strike(t,a,m) for a,m in A[i][5]); return min(h,1.0)
def gone(i,t):  # after the burst it lets go and is dragged back off the frame
    u=sat((t-BURST-.05-.02*i)/.62); return 1-u*u*(3-2*u)
def frames(P):
    d=np.gradient(P,axis=0); d/=np.linalg.norm(d,axis=1,keepdims=True)+1e-9; a=np.cross(d,[.13,.27,.95]); a/=np.linalg.norm(a,axis=1,keepdims=True)+1e-9; return d,a,np.cross(d,a)
def line(i,s,t):
    P=bez(A[i][:4],s); d,a,b=frames(P); k=np.sin(np.pi*sat(s))[:,None]
    return P+k*(a*(.10*np.sin(s*9+i*2-t*3.1)+.05*np.sin(s*21-t*5+i))[:,None]+b*(.09*np.cos(s*8+i-t*2.6)+.04*np.sin(s*24+t*4+i*3))[:,None])
def tendril(i,t):
    h=min(head(i,t),gone(i,t)) if t>BURST else head(i,t)
    if h<.03: return []
    R0=A[i][4]*1.75; n=int(14+46*h); s=np.linspace(0,h,n); P=line(i,s,t); d,a,b=frames(P); q=s/h; L=[]
    tip=(1-q)**.55 if t<BURST else (1-q)**.4
    rad=R0*(.10+.62*tip+.30*(1-s))
    for j in range(3):   # swallowed lumps, travelling inwards
        c=((t*.55+j/3+i*.37)%1.15); rad=rad*(1+.38*np.exp(-((s-c)/.035)**2)*smooth(q,1.0,.9))
    pull=1.0
    for at,_ in A[i][5]:
        if t>at: pull-=.22*np.exp(-(t-at)*7)     # drawn thin as it strikes
    rad=rad*pull; tw=9.0+2*(i%3)
    L.append(strand(P,rad*.62))
    for j in range(4):   # sinew wound round a core
        ph=j*np.pi/2+s*tw*(1 if i%2 else -1)+.5*np.sin(s*13+j*2+t*1.4); o=rad*(.62+.16*np.sin(s*31+j*4+i))
        L.append(strand(P+a*(np.cos(ph)*o)[:,None]+b*(np.sin(ph)*o)[:,None],rad*(.40+.10*np.sin(s*17+j*3-t*2))))
    if t<BURST:
        op=.25+sum(np.exp(-max(t-at-.03,0)*5)*(t>at) for at,_ in A[i][5]); op*=smooth(1-h,.0,.10)
        if op>.03:
            m=9; w=np.linspace(0,1,m)
            for j in range(4):   # the hand
                f=j*np.pi/2+i+.4*np.sin(t*7+j); e=a[-1]*np.cos(f)+b[-1]*np.sin(f); l=R0*(2.6+1.1*np.sin(i*3+j*5))*min(op,1.25)
                X=P[-1]+d[-1]*(w*l)[:,None]+e*(np.sin(w*2.4)*l*.55*min(op,1))[:,None]
                L.append(strand(X,rad[-2]*.75*(1-w)**.8+.006))
    # Side shoots grab at nothing and hold.
    rs=np.random.default_rng(100+i)
    for j in range(3):
        c=rs.uniform(.40,.92); 
        if c>h: continue
        f=rs.uniform(0,6.28); born=0
        for at,_ in A[i][5]:
            if head(i,at+.10)>c: born=at+.04; break
        g=1-np.exp(-max(t-born,0)*16) if born else 0
        if t>BURST: g*=1-smooth(t,BURST,BURST+.3)
        if g<.05: continue
        k=min(int(c/h*(n-1)),n-1); w=np.linspace(0,1,12); e=a[k]*np.cos(f)+b[k]*np.sin(f); l=rs.uniform(.28,.62)*g
        X=P[k]+e*(w*l)[:,None]+d[k]*(np.sin(w*1.7+.3*np.sin(t*4+j))*l*rs.uniform(-.3,.7))[:,None]+b[k]*(np.sin(w*5+t*3+j)*l*.08)[:,None]
        L.append(strand(X,R0*(.30*(1-w)**1.3+.045+.10*np.exp(-((w-1)/.08)**2))))
    return L
LINK=[(0,3,.70,.72,1.62),(0,6,.72,.74,1.56),(1,4,.66,.62,1.70),(1,7,.74,.70,1.66),(2,4,.70,.72,1.74),(3,5,.66,.70,1.84),(3,9,.72,.70,1.80),(2,6,.74,.72,1.82),(7,9,.74,.72,1.92),(5,8,.70,.70,1.95),(0,8,.80,.74,1.90),(1,10,.80,.76,1.96),(0,5,.62,.66,1.98),(11,8,.70,.72,2.02),(12,2,.72,.66,2.04),(0,3,.82,.86,1.98),(1,7,.86,.84,2.0),(4,10,.72,.74,2.04)]
def links(t):
    L=[]
    if t>=BURST+.25: return L
    for n,(i,j,a,b,at) in enumerate(LINK):
        if t<at: continue
        p=line(i,np.array([a,a+1e-3]),t)[0]; q=line(j,np.array([b,b+1e-3]),t)[0]; g=1-np.exp(-(t-at)*20); w=np.linspace(0,1,18); x=p+(q-p)*(w*g)[:,None]
        thin=1-smooth(t,BURST-.05,BURST+.2); x=x+np.array([0,-1,.3])*(np.sin(w*np.pi)*.05*np.sin(t*5+n))[:,None]
        L.append(strand(x,(.010+.034*(2*np.abs(w-.5))**2)*thin))
    return L
fib=np.array([[np.cos(k*2.39996)*np.sqrt(1-z*z),np.sin(k*2.39996)*np.sqrt(1-z*z),z] for k in range(110) for z in [1-2*(k+.5)/110]],np.float32); FIB=T(fib)
def noise(p,t,a=2.3):
    return (torch.sin(p[:,0]*a+1.7*torch.sin(p[:,1]*a*.8+t))*torch.cos(p[:,1]*a*1.1-t*.8+torch.sin(p[:,2]*a+t*.6))+.5*torch.sin(p[:,2]*a*2.1+t*1.3+2*torch.sin(p[:,0]*a*1.7-t)))
def mass(t):
    if t<1.72 or t>BURST+.5: return None
    R=.30*smooth(t,1.72,2.25)+.34*smooth(t,2.1,2.75)-.20*smooth(t,3.10,3.27)+.55*out(t,BURST,BURST+.12)*(1-smooth(t,BURST+.02,BURST+.42))
    if t>BURST: R*=1-smooth(t,BURST+.10,BURST+.46)
    k=np.arange(110); on=smooth(t,2.30,2.95)*(1-smooth(t,3.08,3.20)); burst=np.exp(-max(t-BURST,0)*9)*(t>BURST)
    amp=on*(.10+.34*sat(.5+.9*np.sin(k*2.7+t*(5+k%5)))**2)+burst*(.25+.55*((k*37)%11)/11); amp=T(amp)
    boil=.055*smooth(t,1.9,2.6)
    def f(p):
        q=p/T([1.25,.92,.85]); d=q.norm(dim=1).clamp_min(1e-4); u=q/d[:,None]; c=(u@FIB.T).clamp(0,1)
        s=(amp*torch.exp(-(1-c)*150)).sum(1)
        return ((d-R-s-boil*noise(p*1.6,t*4))*.72).clamp_max(1.5)
    return f
JET=[(np.random.default_rng(40+k).uniform(0,6.28),np.random.default_rng(40+k).uniform(.55,1.25),np.random.default_rng(40+k).uniform(-.5,.9),np.random.default_rng(40+k).uniform(.05,.12)) for k in range(34)]
def jets(t):
    L=[]; u=t-BURST
    if u<=0 or u>.95: return L
    for k,(a,far,zz,rad) in enumerate(JET):
        a=k*2.39996+.3*np.sin(a); d=np.array([np.cos(a)*1.45,np.sin(a)*.95,zz]); lead=3.3*far*(1-np.exp(-u*4.2)); tail=lead*smooth(u,.06,.62+.2*far)
        w=np.linspace(0,1,44); s=tail+(lead-tail)*w; x=d*s[:,None]; b=np.array([-d[1],d[0],0]); x=x+b*(.07*np.sin(s*5+k+u*4)*s)[:,None]+np.array([0,-.9*u*u,0])
        L.append(strand(x,rad*(1-smooth(u,.35,.95))*(.35+.35*np.sin(w*np.pi)+.9*np.exp(-((w-.94)/.07)**2)+.25*np.sin(w*17+k)**2)*(.4+.6*smooth(w,0,.2))))
    return L
# Threads that stay between the two rows, once the sheet is gone.
def feeds():
    F=[]; top,bot=word.boxes[0][4],word.boxes[5][3]
    for x in np.arange(-2.75,2.8,.035):
        up=[y for y in np.arange(top-.04,top+.25,.012) if word.look(x,y)<-.012]; dn=[y for y in np.arange(bot+.04,bot-.35,-.012) if word.look(x,y)<-.012]
        if up and dn and (not F or x-F[-1][0]>.34): F.append((x,up[0]+.03,dn[0]-.03))
    return F
FEED=feeds()
def threads(t):
    L=[]
    if t<BURST+.45: return L
    for k,(x,a,b) in enumerate(FEED):
        g=smooth(t,BURST+.45,BURST+.75); w=np.linspace(0,1,26); m=np.abs(2*w-1); cut=BURST+1.5+.42*((k*5)%9) if k%3 else 99
        rad=(.016+.050*m**5+.010*np.exp(-((w-((t*.33+k*.29)%1.3))/.05)**2))*g*(1-.45*smooth(t,4.2,6.5))
        if t>cut: rad=rad-(t-cut)*.35*(1-m)-.012*smooth(t,cut,cut+.1)   # it lets go in the middle and climbs home
        X=np.stack([x+.05*np.sin(w*np.pi)*np.sin(k*2.1+t*.9)+.012*np.sin(w*14+k-t*2),a+(b-a)*w,.02*np.sin(w*5+k)],1)
        L.append(strand(X,np.maximum(rad,-.05)))
    return L
def name(t):
    if t<BURST: return None
    calm=np.exp(-max(t-BURST-.7,0)*2.2)
    beat=sum(.010*np.exp(-(t-b)*6)*np.sin(min((t-b)*14,np.pi/2)) for b in (4.95,5.95,6.95) if t>b)
    def f(p):
        x,y,z=p[:,0],p[:,1],p[:,2]; n=noise(p*1.3,t*1.1)
        L=word.at(x,y); rho=((x/3.15)**2+(y/1.55)**2).sqrt()+.10*noise(p*.9,3.0)
        age=t-BURST-.50*(rho/1.25).clamp(0,1.4)**1.5
        g=((age-.02)/.55).clamp(0,1); g=1-(1-g)**3
        o=(1-g)*.17-.030*torch.exp(-((age-.45)/.16)**2)-beat+(.0045+.028*calm)*n*(age>0)
        r=.125; D_=.165
        qx=(L+o+r); qz=z.abs()-(D_-r)
        a=(qx.clamp_min(0)**2+qz.clamp_min(0)**2+1e-9).sqrt()+torch.maximum(qx,qz).clamp_max(0)-r
        a=torch.where(age>0,a,torch.full_like(a,1.0))
        # The sheet opens into webbing, the webbing into threads, and the threads let go.
        zz=z-.42*noise(torch.stack([x,y,x*0],1)*.8,2.0+t)*torch.exp(-(age/.38).clamp_min(0))*(age>0)
        E=word.at(x,y,wallE); h=word.at(x,y,wallH); far=L.clamp_min(0)
        keep=torch.zeros_like(h)
        th=.085*(1-.62*smoothT(age,.25,1.1)); sn=smoothT(age,.40+.75*h,.95+1.2*h)
        R=.46*torch.exp(-(age/.17).clamp_min(0)**1.3)+th*(1-sn*(1-keep)*(.35+far*9))-far*.09*(1-keep)-keep*(.016*smoothT(age,.8,1.6)-.010*far)
        R=R-(far-.42).clamp_min(0)*.6-.10*smoothT(age,1.3+.5*h,1.9+.5*h)*(1-keep)
        w=(E*E+(zz*1.1)**2+1e-9).sqrt()-R
        w=torch.where(age>0,w,torch.full_like(a,1.0))
        return a,w*.85
    return f
def smoothT(x,a,b): u=((x-a)/(b-a)).clamp(0,1); return u*u*(3-2*u)
goo=Goo((-5.5,-3.3,-1.1),(5.5,3.3,1.3),.0135,k=.030)
def build(f):
    t=f/60; S=[s for i in range(len(A)) for s in tendril(i,t)]+links(t)+jets(t)+threads(t); m=mass(t); w=name(t)
    def extra(p):
        o=[]
        if m: o.append(m(p))
        if w: o+=list(w(p))
        return o
    return goo.mesh(S,extra,2.9 if BURST<t<BURST+1.6 else 1.7)
if __name__=="__main__":
    import time
    o=sys.argv[1]; os.makedirs(o,exist_ok=True); io=ThreadPoolExecutor(4); J=[]
    for f in map(int,sys.argv[2:]):
        if os.path.exists(f"{o}/{f}.mesh"): continue
        z=time.time(); M=build(f); J.append(io.submit(save,f"{o}/{f}.mesh",M)); print(f,None if M is None else (len(M[0]),len(M[2])),round(time.time()-z,2),flush=True)
    [j.result() for j in J]
