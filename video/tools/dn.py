# OIDN (LDR) over PNG frames. usage: dn.py out_dir in.png...   Temporal: averages nothing; one image each.
import ctypes as C,numpy as np,sys,os
from PIL import Image
D=os.path.expanduser("~/.cache/transfusion-video/oidn/oidn-2.5.1.x86_64.linux/lib/")
o=C.CDLL(D+"libOpenImageDenoise.so.2")
P=C.c_void_p
def f(n,r,*a):
    x=getattr(o,n); x.restype=r; x.argtypes=a; return x
newDev=f("oidnNewDevice",P,C.c_int); commitD=f("oidnCommitDevice",None,P); newF=f("oidnNewFilter",P,P,C.c_char_p)
setImg=f("oidnSetFilterImage",None,P,C.c_char_p,P,C.c_int,C.c_size_t,C.c_size_t,C.c_size_t,C.c_size_t,C.c_size_t)
setB=f("oidnSetFilterBool",None,P,C.c_char_p,C.c_bool); setI=f("oidnSetFilterInt",None,P,C.c_char_p,C.c_int)
commit=f("oidnCommitFilter",None,P); ex=f("oidnExecuteFilter",None,P); err=f("oidnGetDeviceError",C.c_int,P,C.POINTER(C.c_char_p))
newBuf=f("oidnNewBuffer",P,P,C.c_size_t); wr=f("oidnWriteBuffer",None,P,C.c_size_t,C.c_size_t,P); rd=f("oidnReadBuffer",None,P,C.c_size_t,C.c_size_t,P)
dev=newDev(int(os.environ.get("DN","1"))); commitD(dev); flt=None
out=sys.argv[1]; os.makedirs(out,exist_ok=True)
for p in sys.argv[2:]:
    im=np.asarray(Image.open(p).convert("RGB"),np.float32)/255; im=np.ascontiguousarray(im); h,w,_=im.shape; n=im.nbytes
    if flt is None:
        a=newBuf(dev,n); b=newBuf(dev,n); flt=newF(dev,b"RT")
        setImg(flt,b"color",a,3,w,h,0,0,0) if False else None
        sb=f("oidnSetFilterImage",None,P,C.c_char_p,P,C.c_int,C.c_size_t,C.c_size_t,C.c_size_t,C.c_size_t,C.c_size_t)
        sb(flt,b"color",a,3,w,h,0,0,0); sb(flt,b"output",b,3,w,h,0,0,0); setB(flt,b"srgb",True); setI(flt,b"quality",6); commit(flt)
    wr(a,0,n,im.ctypes.data); ex(flt); r=np.empty_like(im); rd(b,0,n,r.ctypes.data)
    m=C.c_char_p()
    if err(dev,C.byref(m)): print("ERR",m.value); sys.exit(1)
    Image.fromarray((np.clip(r,0,1)*255+0.5).astype(np.uint8)).save(os.path.join(out,os.path.basename(p)),compress_level=1)
