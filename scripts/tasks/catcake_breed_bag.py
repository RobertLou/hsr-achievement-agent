import os,sys,time,cv2,numpy as np
ROOT_DIR=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0,os.path.join(ROOT_DIR,'scripts')); sys.path.insert(0,os.path.join(ROOT_DIR,'scripts','tools'))
from loop_runner import HSRLoopContext, find_text
tpl=cv2.imread(os.path.join(ROOT_DIR,'assets','templates','bag_tpl.png'),0)
goal=int(sys.argv[1]); gained=0; fed=0; muts=0; log=[]
t0=time.time()
with HSRLoopContext(check_foreground=True, auto_save_ach=True) as ctx:
    ctx.ensure_safe()
    r=0
    while gained<goal and time.time()-t0<float(sys.argv[2]):
        r+=1
        for _ in range(16):
            im=ctx.grab_pil(); items=ctx.ocr_screen(im,scale=0.5,min_conf=0.45)
            t=" | ".join(x[0] for x in items)
            if "投喂" in t or ("忽略" in t and "材料" in t):
                muts+=1
                g=cv2.cvtColor(np.array(im.resize((1280,720))),cv2.COLOR_RGB2GRAY)
                res=cv2.matchTemplate(g,tpl,cv2.TM_CCOEFF_NORMED); _,mx,_,loc=cv2.minMaxLoc(res)
                if mx>0.6:
                    cx=(loc[0]+40)*2; cy=(loc[1]+35)*2; fed+=1
                    ctx.click(cx,cy,post_ms=600); ctx.click(1610,1250,post_ms=3500); log.append(f"R{r} fed bag score={mx:.2f}"); pass
                else:
                    ctx.click(950,1250,post_ms=2000); log.append(f"R{r} ignored score={mx:.2f}")
                continue
            rv=find_text(items,["收下"],y_range=(1100,1380))
            if rv:
                if "垃圾糕" in t: gained+=1; log.append(f"R{r} GOT 垃圾糕: {t[:80]}")
                else: log.append(f"R{r} res: {t[20:90]}")
                ctx.click(rv[1],rv[2],post_ms=1000); break
            if "继续培育" in t or ("提示" in t and "确认" in t):
                ctx.click(1530,880,post_ms=3000); continue
            if "开始培育" in t:
                ctx.click(1680,1100,post_ms=900); continue
            time.sleep(0.5)
print("gained",gained,"fed",fed,"muts",muts,"rounds",r); print("\n".join(log))



