"""用無頭瀏覽器把素材盒從頭操作一遍，並拍下桌機和手機的畫面。先在 8290 開一個空白資料夾的聲畫台，目前資料夾要有 a.png b.png s.wav v.mp4，作品用 tools/fake_takes.py 做好三件。伺服器要設 STUDIO_LIMITS=61,83 STUDIO_AUTO_OFF=45。"""
from playwright.sync_api import sync_playwright
U="http://127.0.0.1:8290"
with sync_playwright() as p:
    b=p.chromium.launch(args=["--no-sandbox"])
    def page(w,h):
        c=b.new_context(viewport={"width":w,"height":h},locale="zh-TW"); g=c.new_page()
        g.set_default_timeout(15000); g.on("pageerror",lambda e:print("JS錯誤",e)); g.goto(U,timeout=60000,wait_until="domcontentloaded"); g.wait_for_timeout(1500); return g
    def busy(g):  # 假裝有一支正在出
        def fake(route):
            r=route.fetch(); d=r.json(); d.update(job=dict(id="x",stage="顯影",step=3,steps=8,progress=.42,eta=742,began=d["now"]-600,quality="standard",still=False,seconds=15,variants=4,shape="wide"),queue=[dict(id="y",quality="draft",still=True,seconds=5)]); route.fulfill(response=r,json=d)
        g.route("**/api/state",fake)
    g=page(1440,900)
    def say(t): d=g.evaluate("JSON.parse(localStorage.draft||'{}')"); print(t,"|",g.locator("#toast").inner_text(),"| 盒",g.locator("#box-items li").count(),"| 格",[k for k,v in (d.get('slots') or {}).items() if v],[r['role'] for r in d.get('refs') or []],"| 亮",g.locator(".put [aria-pressed=true]").all_inner_texts())
    try:
        g.screenshot(path="n0.png")
        with g.expect_file_chooser() as f: g.click("#box-add")
        print("多選",f.value.is_multiple()); f.value.set_files(["a.png","b.png","s.wav","v.mp4"]); g.wait_for_timeout(3500); say("上傳四個")
        B=lambda t,n:g.locator("#box-items li",has_text=t).get_by_role("button",name=n,exact=True)
        B("a.png","首圖").click(); say("a首圖"); B("b.png","首圖").click(); say("b換首圖"); B("b.png","首圖").click(); say("再按拿掉")
        B("a.png","首圖").click(); B("a.png","參考").click(); B("b.png","尾圖").click(); B("v.mp4","參考").click(); B("s.wav","自備聲音").click(); say("放滿"); g.wait_for_timeout(300)
        g.screenshot(path="n1.png",full_page=True)
        g.locator("#box-items li",has_text="a.png").locator(".gone").click(); say("移除使用中的")
        g.locator('[data-slot="first"] .drop-x').click(); say("格子按x"); g.locator("#refs .x").first.click(); say("參考按x")
        g.locator('[data-slot="first"]').click(); print("點空格子沒事",g.locator("#box-items li").count())
        g.evaluate("""async()=>{const c=document.createElement('canvas');c.width=c.height=64;const bl=await new Promise(r=>c.toBlob(r));for(const [T,k] of [['paste','clipboardData'],['drop','dataTransfer']]){const d=new DataTransfer();d.items.add(new File([bl],T+'.png',{type:'image/png'}));document.querySelector('#prompt').dispatchEvent(T==='paste'?new ClipboardEvent(T,{clipboardData:d,bubbles:true,cancelable:true}):new DragEvent(T,{dataTransfer:d,bubbles:true,cancelable:true}));await new Promise(r=>setTimeout(r,1500));}}"""); say("貼上加拖放")
        g.locator("#box-items li",has_text="paste.png").locator(".gone").click(); g.wait_for_timeout(500); say("移除沒在用的")
        g.locator(".take>button:first-child").first.click(); g.wait_for_timeout(500)
        for n in ("當尾圖","當參考圖","放進素材盒","當首圖"): g.get_by_role("button",name=n,exact=True).first.click(); g.wait_for_timeout(700); say(n)
        g.reload(); g.wait_for_timeout(1500); say("重新整理")
        tell=lambda t:print(t,"|",g.locator("#toast").inner_text().replace("\n"," "),"| 原因",g.locator("#why").inner_text(),"| 出片可按",g.locator("#roll").is_enabled())
        g.fill("#prompt","【畫面過程】\n0.0–5.0 秒\n阿伯端碗。"); g.select_option("#quality","standard"); g.evaluate("()=>{const s=document.querySelector('#seconds');s.value=15;s.dispatchEvent(new Event('input'))}"); g.select_option("#variants","4"); g.wait_for_timeout(700); tell("超量"); g.screenshot(path="n3.png")
        g.locator("#why button").last.click(); g.wait_for_timeout(700); tell("按建議"); print("現在",g.locator("#seconds-out").inner_text(),g.locator("#variants").input_value(),"長度上限",g.locator("#seconds").get_attribute("max"))
        g.locator(".take>button:first-child").nth(1).click(); g.wait_for_timeout(1200); print("成片按鈕",g.locator("#caption .quiet").all_inner_texts())
        g.get_by_role("button",name="接著拍",exact=True).click(); g.locator("#after").wait_for(); g.wait_for_timeout(300); say("接著拍"); print(g.locator("#after").inner_text(),"| 參考",g.locator("#refs li").count()); g.screenshot(path="n4.png",full_page=True)
        g.click("#pick"); g.click("#pick-all"); g.wait_for_timeout(300); print("選取列",[x for x in g.locator(".shelf-head").inner_text().split("\n") if x]); g.locator(".take>button:first-child").first.click(); g.wait_for_timeout(200); print("選影片",[x for x in g.locator(".shelf-head").inner_text().split("\n") if x],g.locator("#pick-merge").get_attribute("href")); g.screenshot(path="n5.png"); g.click("#pick")
        n=g.locator(".take").count(); g.locator(".take .drop-x").first.click(); g.wait_for_timeout(900); m=g.locator(".take").count(); tell("刪一件"); g.locator("#toast button").click(); g.wait_for_timeout(900); print("件數",n,m,g.locator(".take").count())
        g.evaluate("()=>{const d=JSON.parse(localStorage.draft);d.slots.first=null;d.refs=[];localStorage.draft=JSON.stringify(d)}"); g.reload(); g.wait_for_timeout(1500)
        k=g.locator("#box-items li").count(); g.locator("#box-items li",has_text="a.png").locator(".gone").click(); g.wait_for_timeout(600); print("素材",k,g.locator("#box-items li").count()); g.wait_for_timeout(8500)
        g.locator(".take>button:first-child").nth(1).click(); g.wait_for_timeout(700); g.get_by_role("button",name="用這組設定",exact=True).click(); g.wait_for_timeout(700); say("缺素材"); tell("缺素材")
        def odd(route):
            q=route.fetch(); d=q.json(); d.update(off_in=312); route.fulfill(response=q,json=d)
        g.route("**/api/state",odd); g.wait_for_timeout(1800); print("倒數",g.locator("#alert").inner_text().replace("\n"," ")); g.screenshot(path="n6.png"); g.unroute("**/api/state")
        busy(g); g.locator(".take>button:first-child").last.click(); g.wait_for_timeout(1800); g.screenshot(path="n2.png"); print("進度列",g.locator("#now").inner_text().replace("\n"," ")); g.click("#now-look"); g.wait_for_timeout(400); print("回到預覽",g.locator("#now-back").is_hidden())
    except Exception as e: print("停在",str(e)[:600]); g.screenshot(path="nerr.png")
    g=page(390,844); B=lambda t,n:g.locator("#box-items li",has_text=t).get_by_role("button",name=n,exact=True)
    for t,n in (("drop.png","首圖"),("b.png","參考"),("s.wav","自備聲音")): B(t,n).click()
    busy(g); g.wait_for_timeout(2000); g.screenshot(path="nm.png",full_page=True); print("橫向溢出",g.evaluate("document.documentElement.scrollWidth-innerWidth"))
    b.close()
