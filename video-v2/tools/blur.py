# blur.py <shot> <shutter> : motion blur for a finished shot, along its own optical flow. final/<shot> -> blur/<shot>
import cv2,numpy as np,os,sys,glob
from concurrent.futures import ProcessPoolExecutor
R=os.path.expanduser("~/.cache/transfusion-video"); S,SH=sys.argv[1],float(sys.argv[2]); cv2.setNumThreads(1)
def read(i): return cv2.imread(f"{R}/final/{S}/f{i}.png",cv2.IMREAD_COLOR)
def one(a):
    i,last=a; j=i+1 if i<last else i-1; x=read(i); g=[cv2.GaussianBlur(cv2.cvtColor(q,cv2.COLOR_BGR2GRAY),(0,0),1.2) for q in (x,read(j))]
    d=cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM); f=d.calc(g[0],g[1],None); b=d.calc(g[1],g[0],None)
    h,w=f.shape[:2]; X,Y=np.meshgrid(np.arange(w,dtype=np.float32),np.arange(h,dtype=np.float32))
    # Trust the flow only where going there and back lands home: moving light and torn liquid do not.
    e=np.hypot(*cv2.split(f+cv2.remap(b,X+f[...,0],Y+f[...,1],cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE))); n=np.hypot(f[...,0],f[...,1])
    k=cv2.GaussianBlur(np.exp(-(e/(2+.12*n))**2)*np.minimum(1,90/(n+1e-3)),(0,0),5); f=f*k[...,None]*(1 if j>i else -1)
    f=cv2.GaussianBlur(cv2.merge([cv2.medianBlur(f[...,k].copy(),5) for k in (0,1)]),(0,0),6)
    l=(x.astype(np.float32)/255)**2.2; o=np.zeros_like(l); N=25
    for s in (np.linspace(-.5,.5,N)*SH).tolist(): o+=cv2.remap(l,X-f[...,0]*s,Y-f[...,1]*s,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
    m=float(np.percentile(np.hypot(f[...,0],f[...,1]),90))
    cv2.imwrite(f"{R}/blur/{S}/f{i}.png",np.clip((o/N)**(1/2.2)*65535+.5,0,65535).astype(np.uint16)); return m
if __name__=="__main__":
    os.makedirs(f"{R}/blur/{S}",exist_ok=True); fs=sorted(int(os.path.basename(p)[1:-4]) for p in glob.glob(f"{R}/final/{S}/f*.png"));
    if len(sys.argv)>3: todo=[int(q) for q in sys.argv[3:]]
    else: todo=fs
    with ProcessPoolExecutor(14) as ex: m=list(ex.map(one,[(i,fs[-1]) for i in todo]))
    print(S,len(m),"pixels a picture, 90th percentile: %.1f median, %.1f most"%(np.median(m),max(m)))
