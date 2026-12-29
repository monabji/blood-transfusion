import torch,soundfile as sf,numpy as np,random,sys
from voxcpm import VoxCPM
from lines import L
m=VoxCPM.from_pretrained("openbmb/VoxCPM2",load_denoiser=False)
ref=sys.argv[1]; tag=sys.argv[2]; N=int(sys.argv[3]); only=sys.argv[4].split(",") if len(sys.argv)>4 else list(L)
T="Your coding agent... is bleeding tokens. Every log. Every lockfile. Every thousand-line file. And on every single turn, you pay for it."
for k in only:
  for s in range(N):
    torch.manual_seed(s*13+3);np.random.seed(s);random.seed(s)
    kw=dict(reference_wav_path=ref)
    if s%2: kw.update(prompt_wav_path=ref,prompt_text=T)
    try: w=m.generate(text=L[k],cfg_value=2.0,inference_timesteps=20,**kw)
    except Exception as e: print("ERR",k,s,e,flush=True); continue
    sf.write(f"line/{tag}_{k}_{s}.wav",w,m.tts_model.sample_rate); print(k,s,flush=True)
