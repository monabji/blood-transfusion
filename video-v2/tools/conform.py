# All finals, one intra-only reel. Writes kit/reel.blood's table too, so picture and film always agree.
# Shots carried over from the first cut are read from its cache, which is never written.
import cv2,numpy as np,subprocess,os,sys
A=os.path.expanduser("~/.cache/transfusion-video"); R=os.path.expanduser("~/.cache/transfusion-video-v2")
# name, first picture, count, home
S=[("drop",0,70,A),("flood",0,176,A),("sick",0,140,A),("near",0,66,A),("bag",0,165,A),("creature",0,436,R),("vein",15,150,A),("press",0,160,A),("slice",0,436,R),("vials",0,190,A),("columns",0,210,A),("bullet",0,205,A),("console",0,54,A),("power",0,145,A),("pool",0,490,R)]
NAME={"creature":"title","slice":"blade","pool":"end"}
k=os.path.expanduser("~/.t3/projects/blood-transfusion/video-v2/kit/reel.blood"); s=open(k).read().split("\n"); out=[]; off=0; tab=[]
for n,a,c,h in S: tab.append(f"pub const R_{NAME.get(n,n).upper()}: Take = Take {{ first: {off}, count: {c} }}"); off+=c
i=[j for j,l in enumerate(s) if l.startswith("pub const R_")]; s[i[0]:i[-1]+1]=tab; open(k,"w").write("\n".join(s))
if "table" in sys.argv: sys.exit()

def pic(f):
    x=cv2.imread(f,cv2.IMREAD_UNCHANGED)[...,2::-1]; return x.astype(np.float32)/(65535 if x.dtype==np.uint16 else 255)
def enc(path): return subprocess.Popen(["ffmpeg","-v","error","-y","-f","rawvideo","-pix_fmt","rgb48le","-s","1920x1080","-r","30","-i","-","-vf","scale=out_color_matrix=bt709:out_range=tv,format=yuv420p","-c:v","libx264","-preset","fast","-crf","7","-threads","4","-g","1","-bf","0","-colorspace","bt709","-color_primaries","bt709","-color_trc","bt709","-color_range","tv",path],stdin=subprocess.PIPE)
def one(a):
    n,first,c,home=a; cv2.setNumThreads(2); rng=np.random.default_rng(7); p=enc(f"{R}/seg/{n}.mp4"); last=None; miss=0
    for i in range(c):
        f=f"{home}/final/{n}/f{first+i}.png"; b=f"{home}/blur/{n}/f{first+i}.png"
        if os.path.exists(b): f=b
        if os.path.exists(f): last=pic(f)
        else: miss+=1
        x=np.zeros((1080,1920,3),np.float32) if last is None else last
        if n=="vein":   # the run up to the gate is lit from ahead: open it by up to a stop and a half
            g=1+1.35*max(0,min(1,(100-i)/45)); l=x**2.2*g; x=np.clip(l/(1+0.30*(g-1)*l),0,1)**(1/2.2)
        if n=="flood": x=x*(1-.13*max(0,min(1,(i-118)/16)))   # flash safety
        if n=="near" and i>=28:   # a longer exposure as the crown fills the frame
            y=[pic(q) for q in (f"{home}/blur/near/f{j}.png" for j in (i-1,i+1)) if os.path.exists(q)]; k=.5*min(1,(i-28)/8)
            x=((1-k)*x**2.2+k*sum(q**2.2 for q in y)/len(y))**(1/2.2)
        if n=="columns":   # a lamp panel stands in the corner of the early frames: carry the dark floor across it
            e=x[:,1440:1500].mean(1,keepdims=True); e=np.stack([np.convolve(np.pad(e[:,0,k],20,"edge"),np.ones(41)/41,"valid") for k in range(3)],1)[:,None]
            m=np.clip((np.arange(1920)-1500)/180,0,1); m=(m*m*(3-2*m))[None,:,None]; x=x*(1-m)+e*m
        if n=="slice" and i<84:   # flash safety: the climb is exposed across three pictures, so the lines streak and never strobe
            m=1+2*max(0,min(1,(84-i)/14)); W=[(j,max(0,min(1,m/2+.5-abs(j-i)))) for j in range(max(0,i-1),min(84,i+2))]
            x=(sum(w*pic(f"{home}/final/{n}/f{j}.png")**2.2 for j,w in W if w>0)/sum(w for _,w in W))**(1/2.2)
        if n=="slice" and i<66:   # the corner stays dark while the last figure is still standing in it
            q=np.hypot((np.arange(1920)[None,:]-1540)/560,(np.arange(1080)[:,None]-235)/290); m=np.clip((1.12-q)/.62,0,1); m=(m*m*(3-2*m))[...,None]
            u=max(0,min(1,(66-i)/20)); x=x*(1-.93*u*u*(3-2*u)*m)
        if n=="pool" and 120<=i<470:   # white glints on the ripples would cut through the last two lines: they stay the red of the pool
            m=np.clip((np.arange(1080)-625)/70,0,1)*min(1,(i-120)/30)*min(1,(470-i)/10); m=(m*m*(3-2*m))[:,None]; l=x**2.2
            r=np.minimum(l[...,0],.10+.10*(1-np.exp(-np.maximum(l[...,0]-.10,0)/.10))); y=np.stack([r,np.minimum(l[...,1],r*.03),np.minimum(l[...,2],r*.035)],-1); x=(l+(y-l)*m[...,None])**(1/2.2)
        if n=="bullet":    # the foot of the frame falls into shadow as the figure lands, for the lines beneath it
            u=max(0,min(1,(i-112)/22)); u=u*u*(3-2*u); m=np.clip((np.arange(1080)-850)/115,0,1); m=(m*m*(3-2*m))[:,None,None]; x=x*(1-.95*u*m)
        x=x+rng.uniform(-.5,.5,x.shape[:2]+(1,)).astype(np.float32)/255
        p.stdin.write((np.clip(x,0,1)*65535).astype("<u2").tobytes())
    p.stdin.close(); p.wait(); return n,c,miss
if __name__=="__main__":
    from multiprocessing import Pool
    os.makedirs(R+"/seg",exist_ok=True); only=[a for a in sys.argv[1:] if a!="table"]
    todo=[s for s in S if (s[0] in only if only else True)]
    with Pool(6) as p:
        for q in p.imap(one,todo): print(*q,flush=True)
    open(R+"/seg/reel.txt","w").write("".join(f"file '{R}/seg/{s[0]}.mp4'\n" for s in S))
    subprocess.run(["ffmpeg","-v","error","-y","-f","concat","-safe","0","-i",R+"/seg/reel.txt","-c","copy",R+"/reel.mp4"]); subprocess.run(["ffprobe","-v","error","-show_entries","stream=nb_frames,width","-of","compact",R+"/reel.mp4"])
