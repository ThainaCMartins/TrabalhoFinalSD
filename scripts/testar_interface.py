"""Teste opcional com navegador real. Instalação: pip install playwright; playwright install chromium."""
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile

from executar import Cluster


async def main():
    try:
        from playwright.async_api import async_playwright, expect
    except ImportError:
        raise SystemExit("Instale o teste opcional: python -m pip install playwright && python -m playwright install chromium")
    out=Path(sys.argv[1] if len(sys.argv)>1 else "resultados/interface")
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="chat-browser-") as temp:
        cluster=Cluster(port=18100,base_port=21000,data_dir=temp)
        try:
            await cluster.start()
            async with async_playwright() as p:
                executable=os.environ.get("PLAYWRIGHT_CHROMIUM")
                launch={"headless":True,"args":["--no-sandbox"]}
                if executable:
                    launch["executable_path"]=executable
                browser=await p.chromium.launch(**launch)
                contexts=[await browser.new_context(viewport={"width":1440,"height":950}) for _ in range(3)]
                pages=[await c.new_page() for c in contexts]
                failures=[]
                for page in pages:
                    page.on("pageerror",lambda e:failures.append(str(e)))
                names=[("giovanna","Giovanna Silva"),("colega","Colega do grupo"),("tester","Pessoa de teste")]
                for page,(login,name) in zip(pages,names):
                    await page.goto("http://127.0.0.1:18100")
                    await page.locator('#switch-mode').click()
                    await page.locator('#name').fill(name)
                    await page.locator('#username').fill(login)
                    await page.locator('#password').fill('Teste123!')
                    await page.locator('#enter').click()
                    await expect(page.locator('#workspace')).to_be_visible()
                    await expect(page.locator('#connection-status')).to_have_text('Conectado')
                a,b,c=pages
                await a.locator('#new-conversation').click()
                await a.locator('.user-option').filter(has_text='Colega do grupo').locator('input').check()
                await a.locator('#conversation-form button[type=submit]').click()
                await a.locator('#message-input').fill('Olá! Esta conversa atravessa as réplicas.')
                await a.locator('#send').click()
                await expect(b.locator('#conversations')).to_contain_text('Olá! Esta conversa atravessa as réplicas.')
                await b.locator('.conversation').first.click()
                await expect(b.locator('#messages')).to_contain_text('Olá! Esta conversa atravessa as réplicas.')
                await a.locator('#new-conversation').click()
                await a.locator('#conversation-kind').select_option('group')
                await a.locator('#group-name').fill('Trabalho de Sistemas Distribuídos')
                for name in ['Colega do grupo','Pessoa de teste']:
                    await a.locator('.user-option').filter(has_text=name).locator('input').check()
                await a.locator('#conversation-form button[type=submit]').click()
                for text in ['Pessoal, o chat já está funcionando!','Vamos conferir o histórico e testar a recuperação.','<img src=x onerror=alert(1)>']:
                    await a.locator('#message-input').fill(text)
                    await a.locator('#send').click()
                for page in [b,c]:
                    await expect(page.locator('#conversations')).to_contain_text('Trabalho de Sistemas Distribuídos')
                    await page.locator('.conversation').filter(has_text='Trabalho de Sistemas Distribuídos').click()
                    await expect(page.locator('#messages')).to_contain_text('<img src=x onerror=alert(1)>')
                    assert await page.locator('#messages img').count()==0
                await b.locator('#message-input').fill('Recebi por aqui. Podemos começar a demonstração!')
                await b.locator('#send').click()
                await expect(a.locator('#messages')).to_contain_text('Recebi por aqui.')
                await a.screenshot(path=str(out/'chat_desktop.png'),full_page=True)
                await b.reload()
                await expect(b.locator('#connection-status')).to_have_text('Conectado')
                await b.locator('.conversation').filter(has_text='Trabalho de Sistemas Distribuídos').click()
                await expect(b.locator('#messages')).to_contain_text('Recebi por aqui.')
                await c.set_viewport_size({"width":390,"height":844})
                await c.screenshot(path=str(out/'chat_mobile.png'),full_page=True)
                assert await c.evaluate('document.documentElement.scrollWidth <= innerWidth')
                await c.locator('#back').click()
                await expect(c.locator('#conversations')).to_be_visible()
                await expect(c.locator('#active-chat')).not_to_be_visible()
                # O navegador deve reconectar e preservar a mensagem ainda sem ACK.
                status=await a.evaluate("fetch('/api/status').then(r=>r.json())")
                # Derruba ambas em sequência, mantendo a interrupção curta e recuperável.
                await asyncio.to_thread(cluster.stop_node,'chat-1')
                await asyncio.to_thread(cluster.stop_node,'chat-2')
                await expect(a.locator('#connection-status')).to_have_text('Reconectando...',timeout=10000)
                await a.locator('#message-input').fill('Mensagem enviada durante a recuperação')
                await a.locator('#send').click()
                cluster.spawn('chat-1');cluster.spawn('chat-2')
                await asyncio.sleep(2)
                await expect(a.locator('#connection-status')).to_have_text('Conectado',timeout=25000)
                await expect(a.locator('#messages')).to_contain_text('Mensagem enviada durante a recuperação',timeout=15000)
                assert await a.locator('.bubble').filter(has_text='Mensagem enviada durante a recuperação').count()==1
                await a.locator('#logout').click()
                await expect(a.locator('#access')).to_be_visible()
                await a.screenshot(path=str(out/'login_desktop.png'),full_page=True)
                assert not failures,failures
                result={"timestamp_utc":datetime.now(timezone.utc).isoformat(),"browser":"Chromium via Playwright","success":True,"checks":["Cadastro e login de três usuários em contextos isolados","Conversa privada pela interface","Grupo e recebimento nos três usuários","HTML exibido como texto sem executar","Histórico após recarregar a página","Layout móvel sem transbordamento horizontal","Navegação móvel","Reconexão e reenvio automático com uma única mensagem persistida","Logout"],"javascript_errors":failures}
                (out/'interface.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
                print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
                await browser.close()
        finally:
            await asyncio.to_thread(cluster.stop)


if __name__=='__main__':
    asyncio.run(main())
