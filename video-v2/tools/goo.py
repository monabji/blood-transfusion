# Implicit liquid on the GPU: strands, letters and masses joined by one smooth union, meshed with surface nets.
import numpy as np,torch,os,struct
from fontTools.ttLib import TTFont
from PIL import Image,ImageDraw,ImageFont
from scipy import ndimage as nd
D=torch.device("cuda"); F32=torch.float32
torch.set_grad_enabled(False)
FONT=os.path.expanduser("~/.cache/transfusion-video/fonts/lcc.ttf")
def T(x): return torch.as_tensor(np.asarray(x,np.float32),device=D)
def sat(x): return np.clip(x,0,1)
def smooth(x,a,b): u=sat((x-a)/(b-a)); return u*u*(3-2*u)
def out(x,a,b): u=1-sat((x-a)/(b-a)); return 1-u**4

class Word:
    """Signed distance (scene units, negative inside) of set lines on a WxH raster at U px per unit, y up."""
    def __init__(s,lines,W,H,U,soft=1.0,S=2):
        im=Image.new("L",(W*S,H*S),0); d=ImageDraw.Draw(im); s.U=U; s.W=W; s.H=H; s.boxes=[]
        for txt,width,top,track in lines:
            size=2600
            while True:
                f=ImageFont.truetype(FONT,size); w=sum(f.getlength(c) for c in txt)+track*size*(len(txt)-1)
                if w<=width*S: break
                size-=4
            c=f.getbbox("T"); x=(W*S-w)/2; y=top*S-c[1]
            for ch in txt:
                d.text((x,y),ch,font=f,fill=255); cw=f.getlength(ch); s.boxes.append((ch,(x/S-W/2)/U,((x+cw)/S-W/2)/U,(H/2-top)/U,(H/2-top-(c[3]-c[1])/S)/U)); x+=cw+track*size
        m=np.asarray(im)>127; q=nd.distance_transform_edt(~m)-nd.distance_transform_edt(m)
        q=nd.zoom(q,1/S,order=1)[:H,:W]/S/U; s.np=nd.gaussian_filter(q.astype(np.float32),soft); s.t=T(s.np)[None,None]
    def at(s,x,y,tex=None):
        g=torch.stack([x*s.U/(s.W*.5),-y*s.U/(s.H*.5)],-1)[None,None]
        return torch.nn.functional.grid_sample(s.t if tex is None else tex,g,mode="bilinear",padding_mode="border",align_corners=False)[0,0,0]
    def look(s,x,y):
        i=int(np.clip((x*s.U)+s.W/2,0,s.W-1)); j=int(np.clip(s.H/2-y*s.U,0,s.H-1)); return s.np[j,i]

def web(W,H,U,cell,seed):
    """Distance to the walls of a random foam, plus a number per wall. The strands that hang between things."""
    r=np.random.default_rng(seed); nx,ny=int(W/U/cell)+3,int(H/U/cell)+3
    gx,gy=np.meshgrid(np.arange(nx),np.arange(ny)); p=np.stack([(gx+r.uniform(-.42,.42,gx.shape)-1)*cell-W/U/2,(gy+r.uniform(-.42,.42,gx.shape)-1)*cell-H/U/2],-1).reshape(-1,2)
    from scipy.spatial import cKDTree
    X,Y=np.meshgrid((np.arange(W)+.5-W/2)/U,(H/2-np.arange(H)-.5)/U); q=np.stack([X,Y],-1).reshape(-1,2)
    q=q+0.04*np.stack([np.sin(q[:,1]*7+1),np.sin(q[:,0]*6)],-1); d,i=cKDTree(p).query(q,2)
    a,b=p[i[:,0]],p[i[:,1]]; e=np.abs(((q-(a+b)/2)*(b-a)).sum(1)/np.linalg.norm(b-a,axis=1))
    lo,hi=np.minimum(i[:,0],i[:,1]).astype(np.int64),np.maximum(i[:,0],i[:,1]).astype(np.int64)
    h=np.modf(np.abs(np.sin(lo*127.1+hi*311.7)*43758.5453))[0]
    return T(e.reshape(H,W))[None,None],T(nd.uniform_filter(h.reshape(H,W),5))[None,None]

def strand(P,R): return (np.asarray(P,np.float32),np.asarray(R,np.float32))

class Goo:
    """extra(p)-> list of fields; strands: list of (points, radii)."""
    def __init__(s,lo,hi,h,k=0.035):
        s.lo=np.asarray(lo,np.float32); s.h=h; s.n=(np.ceil((np.asarray(hi)-s.lo)/h/8).astype(int)*8); s.k=k
        b=s.n//8; g=torch.stack(torch.meshgrid(*[torch.arange(int(v),device=D) for v in b],indexing="ij"),-1).reshape(-1,3)
        # Neighbours in memory are neighbours in space, so a chunk sees few strands.
        key=sum(((g[:,a]>>i)&1)<<(3*i+a) for i in range(8) for a in range(3)); s.b=g[torch.argsort(key)]; s.bn=b
        s.cell=torch.stack(torch.meshgrid(*[torch.arange(8,device=D)]*3,indexing="ij"),-1).reshape(-1,3)
    def pack(s,strands):
        A=[];B=[];ra=[];rb=[];G=[]
        for i,(p,r) in enumerate(strands): A.append(p[:-1]);B.append(p[1:]);ra.append(r[:-1]);rb.append(r[1:]);G.append(np.full(len(p)-1,i))
        if not A: s.S=None; return
        s.S=tuple(T(np.concatenate(v)) for v in (A,B,ra,rb))+(torch.as_tensor(np.concatenate(G),device=D),)
    def eval(s,p,extra):
        """Field at points p (N,3): one chunk, spatially close."""
        fs=list(extra(p)); acc=None
        if s.S is not None:
            A,B,ra,rb,G=s.S; lo=p.amin(0)-.22; hi=p.amax(0)+.22; m=torch.maximum(ra,rb)[:,None]
            keep=((torch.minimum(A,B)-m<hi)&(torch.maximum(A,B)+m>lo)).all(1)
            if keep.any():
                A,B,ra,rb,G=(v[keep] for v in s.S); u,G=torch.unique(G,return_inverse=True)
                ab=B-A; l=(ab*ab).sum(1).clamp_min(1e-9); d=torch.full((p.shape[0],len(u)),9.0,device=D)
                step=max(1,int(9e7//p.shape[0]))
                for i in range(0,len(A),step):
                    a=A[i:i+step]; h=((p@ab[i:i+step].T-(a*ab[i:i+step]).sum(1))/l[i:i+step]).clamp(0,1)
                    q=(p*p).sum(1)[:,None]-2*(p@a.T)+(a*a).sum(1)-0
                    pa=p@ab[i:i+step].T-(a*ab[i:i+step]).sum(1)
                    dd=(q-2*h*pa+h*h*l[i:i+step]).clamp_min(1e-10).sqrt()-(ra[i:i+step]+h*(rb[i:i+step]-ra[i:i+step]))
                    d.scatter_reduce_(1,G[i:i+step][None].expand(p.shape[0],-1),dd,"amin")
                acc=torch.exp(-(d/s.k).clamp(-40,40)).sum(1)
        for f in fs: e=torch.exp(-(f/s.k).clamp(-40,40)); acc=e if acc is None else acc+e
        if acc is None: return torch.full((p.shape[0],),1.0,device=D)
        return -s.k*torch.log(acc.clamp_min(1e-18))
    def mesh(s,strands,extra,lip=1.7):
        s.pack(strands); lo=T(s.lo); h=s.h
        c=lo+(s.b.float()*8+4)*h; f=torch.cat([s.eval(q,extra) for q in c.split(1024)]); act=s.b[f.abs()<8*h*.87*lip+s.k]
        V=torch.full(tuple(int(v) for v in s.n),1.0,device=D)
        # Blocks that are deep inside must read as inside.
        ins=s.b[(f<0)]; 
        if len(ins):
            M=torch.zeros(tuple(int(v) for v in s.bn),dtype=torch.bool,device=D); M[ins[:,0],ins[:,1],ins[:,2]]=True
            V.masked_fill_(M.repeat_interleave(8,0).repeat_interleave(8,1).repeat_interleave(8,2),-1.0)
        for q in act.split(32):
            I=(q[:,None]*8+s.cell).reshape(-1,3); V[I[:,0],I[:,1],I[:,2]]=s.eval(lo+I.float()*h,extra)
        # Open ends are capped at the edge of the box.
        for ax in range(3): V.index_fill_(ax,torch.tensor([0,V.shape[ax]-1],device=D),1.0)
        return s.nets(V,extra)
    def nets(s,V,extra):
        n=V.shape; I=V<0; C=torch.zeros((n[0]-1,n[1]-1,n[2]-1),dtype=torch.uint8,device=D)
        for o in range(8): C+=I[(o>>2)&1:n[0]-1+((o>>2)&1),(o>>1)&1:n[1]-1+((o>>1)&1),(o&1):n[2]-1+(o&1)]
        cells=((C>0)&(C<8)).nonzero(); del C
        if not len(cells): return None
        off=torch.tensor([[(o>>2)&1,(o>>1)&1,o&1] for o in range(8)],device=D); ci=cells[:,None]+off; val=V[ci[...,0],ci[...,1],ci[...,2]]
        E=torch.tensor([[a,b] for a in range(8) for b in range(a+1,8) if bin(a^b).count("1")==1],device=D)
        va,vb=val[:,E[:,0]],val[:,E[:,1]]; x=(va<0)!=(vb<0); t=(va/(va-vb+1e-12)).clamp(0,1)*x
        pt=(off[E[:,0]].float()[None]+t[...,None]*(off[E[:,1]]-off[E[:,0]]).float()[None])*x[...,None]
        P=(cells.float()+pt.sum(1)/x.sum(1,keepdim=True))*s.h+T(s.lo)
        N=torch.zeros(n,dtype=torch.int32,device=D); N[cells[:,0],cells[:,1],cells[:,2]]=torch.arange(len(cells),dtype=torch.int32,device=D)
        tri=[]
        for ax in range(3):
            u,v=(ax+1)%3,(ax+2)%3; a=[slice(None)]*3; b=[slice(None)]*3
            for w in (u,v): a[w]=slice(1,n[w]-1); b[w]=slice(1,n[w]-1)
            a[ax]=slice(0,n[ax]-1); b[ax]=slice(1,n[ax]); A,B=I[tuple(a)],I[tuple(b)]
            e=(A!=B).nonzero()
            if not len(e): continue
            fl=A[e[:,0],e[:,1],e[:,2]]; e[:,u]+=1; e[:,v]+=1
            def nb(du,dv):
                q=e.clone(); q[:,u]-=du; q[:,v]-=dv; return N[q[:,0],q[:,1],q[:,2]]
            a0,a1,a2,a3=nb(1,1),nb(0,1),nb(0,0),nb(1,0); q=torch.where(fl[:,None],torch.stack([a0,a1,a2,a3],1),torch.stack([a0,a3,a2,a1],1))
            tri+= [q[:,[0,1,2]],q[:,[0,2,3]]]
        F=torch.cat(tri); del N,I
        e=s.h*.7; K=torch.tensor([[1,-1,-1],[-1,-1,1],[-1,1,-1],[1,1,1.]],device=D); nrm=[]
        # Normals come from the field, so the skin stays smooth between vertices.
        g=cells>>3; o=torch.argsort(sum(((g[:,a]>>i)&1)<<(3*i+a) for i in range(8) for a in range(3))); Ps=P[o]
        for q in Ps.split(8192): nrm.append(sum(K[i]*s.eval(q+K[i]*e,extra)[:,None] for i in range(4)))
        G=torch.empty_like(P); G[o]=torch.cat(nrm); G=G/G.norm(dim=1,keepdim=True).clamp_min(1e-9)
        return P,G,F
def save(path,M):
    if M is None: P=np.array([[0,-50,0],[.001,-50,0],[0,-50,.001]],np.float32); G=np.tile(np.array([[0,1,0]],np.float32),(3,1)); F=np.array([[0,1,2]],np.uint32)
    else: P,G,F=(m.cpu().numpy() for m in M)
    with open(path+".tmp","wb") as f: f.write(struct.pack("<II",len(P),F.size)+np.hstack([P,G]).astype("<f4").tobytes()+F.astype("<u4").tobytes())
    os.replace(path+".tmp",path); return len(P),len(F)
