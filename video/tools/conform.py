# All finals, one intra-only reel at 30 fps. Order and lengths match video/kit/reel.blood.
import cv2,numpy as np,subprocess,os,glob
from PIL import Image
R=os.path.expanduser("~/.cache/transfusion-video"); S=[("drop",0,70),("flood",0,176),("sick",0,140),("near",0,66),("bag",0,165),("title",0,215),("vein",15,150),("press",0,160),("blade",0,220),("vials",0,190),("columns",0,210),("bullet",0,205),("console",0,54),("power",0,145),("end",0,266)]
p=subprocess.Popen(["ffmpeg","-v","error","-y","-f","rawvideo","-pix_fmt","rgb48le","-s","1920x1080","-r","30","-i","-","-vf","scale=out_color_matrix=bt709:out_range=tv,format=yuv420p","-c:v","libx264","-preset","fast","-crf","7","-g","1","-bf","0","-colorspace","bt709","-color_primaries","bt709","-color_trc","bt709","-color_range","tv",R+"/reel.mp4"],stdin=subprocess.PIPE)
def pic(f):
    x=cv2.imread(f,cv2.IMREAD_UNCHANGED)[...,2::-1]; return x.astype(np.float32)/(65535 if x.dtype==np.uint16 else 255)
rng=np.random.default_rng(7); off=0
for n,a,c in S:
    last=None; miss=0; key=None
    for i in range(c):
        f=f"{R}/final/{n}/f{a+i}.png"
        b=f"{R}/blur/{n}/f{a+i}.png"
        if os.path.exists(b): f=b
        if os.path.exists(f): last=pic(f)
        else:
            miss+=1
            c2=[int(os.path.basename(q)[1:-4]) for q in glob.glob(f"{R}/dn/{n}/f*.png")]
            if c2 and n!="flood":
                b=min(c2,key=lambda q:abs(q-a-i))
                if (n,b)!=key: last=np.asarray(Image.open(f"{R}/dn/{n}/f{b}.png").convert("RGB"),np.float32)/255; key=(n,b)
        x=np.zeros((1080,1920,3),np.float32) if last is None else last
        if n=="vein":   # the run up to the gate is lit from ahead: open it by up to a stop and a half
            g=1+1.35*max(0,min(1,(100-i)/45)); l=x**2.2*g; x=np.clip(l/(1+0.30*(g-1)*l),0,1)**(1/2.2)
        # Flash safety: these three moments sit just over three red flashes a second without help.
        if n=="flood": x=x*(1-.13*max(0,min(1,(i-118)/16)))
        if n=="title":     # letters cross the left edge as the lens pulls back: let that edge fall off
            u=max(0,min(1,(i-40)/20,(125-i)/20)); m=np.clip(1-np.arange(1920)/560,0,1); m=(m*m*(3-2*m))[None,:,None]; x=x*(1-.42*u*m)
        if n=="near" and i>=28:   # a longer exposure as the crown fills the frame
            y=[pic(q) for q in (f"{R}/blur/near/f{j}.png" for j in (i-1,i+1)) if os.path.exists(q)]; k=.5*min(1,(i-28)/8)
            x=((1-k)*x**2.2+k*sum(q**2.2 for q in y)/len(y))**(1/2.2)
        if n=="columns":   # a lamp panel stands in the corner of the early frames: carry the dark floor across it
            e=x[:,1440:1500].mean(1,keepdims=True); e=np.stack([np.convolve(np.pad(e[:,0,k],20,"edge"),np.ones(41)/41,"valid") for k in range(3)],1)[:,None]
            m=np.clip((np.arange(1920)-1500)/180,0,1); m=(m*m*(3-2*m))[None,:,None]; x=x*(1-m)+e*m
        if n=="end":       # sink the wall behind the name; the reds and the small highlights hold
            hi=x.max(2,keepdims=True); sat=(hi-x.min(2,keepdims=True))/(hi+1e-4); w=np.clip((sat-.15)/.4,0,1)
            x=x*(w+(1-w)*(.42+.58*np.clip((hi-.45)/.35,0,1)))
        if n=="bullet":    # the foot of the frame falls into shadow as the figure lands, for the lines beneath it
            u=max(0,min(1,(i-112)/22)); u=u*u*(3-2*u); m=np.clip((np.arange(1080)-850)/115,0,1); m=(m*m*(3-2*m))[:,None,None]; x=x*(1-.95*u*m)
        x=x+rng.uniform(-.5,.5,x.shape[:2]+(1,)).astype(np.float32)/255
        p.stdin.write((np.clip(x,0,1)*65535).astype("<u2").tobytes())
    print(n,off,c,"missing",miss); off+=c
p.stdin.close(); p.wait()
