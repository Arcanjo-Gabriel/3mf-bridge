"""Teste de aceitação da interface (Selenium/Edge headless) — Windows.

Pode testar o código-fonte ou o executável final:
    python ferramentas/verificar_ui.py
    python ferramentas/verificar_ui.py --app ..\\Windows\\Preparar3MF\\Preparar3MF.exe

Usa dados temporários e um HOME temporário (não toca nos dados reais nem nas
ligações reais). Percorre assistente → Avançado → Início → Revisão → confirmar
→ validar → abrir no Slicer Next; testa também o modal de confirmação MCP.
Fecha apenas as janelas do Slicer Next que o teste abriu.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
EVID = RAIZ.parent / "evidencias"


def _python_selenium() -> None:
    candidatos = [os.environ.get("PREPARAR3MF_SELENIUM", ""), str(Path(tempfile.gettempdir()) / "p3mf-selenium")]
    for c in candidatos:
        if c and (Path(c) / "selenium").is_dir():
            sys.path.insert(0, c)
            return


def _slicer_pids() -> set[int]:
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", "Get-Process -Name AnycubicSlicerNext -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id"],
            text=True, encoding="utf-8", errors="replace", timeout=15)
        return {int(x.strip()) for x in out.splitlines() if x.strip().isdigit()}
    except Exception:
        return set()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app", default="", help="Preparar3MF.exe final; omitir para usar principal.py")
    ap.add_argument("--sem-fechar-slicer", action="store_true")
    args = ap.parse_args(argv)
    _python_selenium()
    try:
        from selenium import webdriver
        from selenium.webdriver.common.by import By
        from selenium.webdriver.edge.options import Options
        from selenium.webdriver.support.ui import WebDriverWait
    except Exception as e:
        print(f"Selenium não está disponível: {e}", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="p3mf-ui-aceitacao-"))
    dados = tmp / "dados"; dados.mkdir()
    home = tmp / "home"; home.mkdir()
    url_file = tmp / "url.txt"
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["PREPARAR3MF_HOME"] = str(home)
    env["PREPARAR3MF_DADOS_ANTIGOS"] = str(tmp / "sem-dados")
    for k in list(env):
        if k.startswith("DSH_"):
            env.pop(k, None)
    if args.app:
        app = Path(args.app).resolve()
        if not app.is_file():
            print(f"Executável não encontrado: {app}", file=sys.stderr); return 2
        cmd = [str(app), "--sem-browser", "--dados", str(dados), "--url-file", str(url_file)]
        cwd = str(app.parent)
    else:
        cmd = [sys.executable, str(RAIZ / "principal.py"), "--sem-browser", "--dados", str(dados), "--url-file", str(url_file)]
        cwd = str(RAIZ)
    ev = {"ok": False, "data": time.strftime("%Y-%m-%dT%H:%M:%S"), "passos": [], "app": str(args.app or "principal.py"), "pasta_evidencias": str(EVID / "ui")}
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    slicer_antes = _slicer_pids()
    novatos: set[int] = set()
    drv = None
    try:
        limite = time.time() + 60
        while time.time() < limite and not url_file.is_file():
            if proc.poll() is not None:
                raise RuntimeError(f"O programa terminou antes do URL (código {proc.returncode}).")
            time.sleep(0.2)
        if not url_file.is_file():
            raise RuntimeError("O programa não criou o URL em 60 s.")
        url = url_file.read_text(encoding="utf-8").strip()
        assert url.startswith("http://127.0.0.1:") and "token=" in url
        opts = Options(); opts.add_argument("--headless=new"); opts.add_argument("--window-size=1280,1050"); opts.set_capability("goog:loggingPrefs", {"browser": "ALL"})
        drv = webdriver.Edge(options=opts)
        w = WebDriverWait(drv, 60)
        evid_dir = EVID / "ui"; evid_dir.mkdir(parents=True, exist_ok=True)

        def jsclick(el):
            drv.execute_script('arguments[0].scrollIntoView({block:"center"}); arguments[0].click();', el)

        def screenshot(nome):
            drv.save_screenshot(str(evid_dir / nome))

        def logs_verificar():
            logs = [x for x in drv.get_log("browser") if x.get("level") == "SEVERE"]
            assert not logs, f"Erros de consola: {logs[:3]}"

        drv.get(url)
        w.until(lambda d: d.find_element(By.ID, "btn-wizard-passo1"))
        body = drv.find_element(By.TAG_NAME, "body").text
        estilo = drv.execute_script("""
          const el = h('span', {style: {background: 'rgb(12, 34, 56)', fontSize: '17px'}}, 'x');
          document.body.appendChild(el);
          const cs = getComputedStyle(el);
          const r = {bg: cs.backgroundColor, fs: cs.fontSize, attr: el.getAttribute('style')};
          el.remove();
          r.mal = Array.from(document.querySelectorAll('[style]'))
            .filter((n) => String(n.getAttribute('style')).includes('[object')).length;
          return r;
        """)
        assert "Slicer Next 2.0.0.7" in body, body[:600]
        assert not estilo["mal"] and estilo["bg"] == "rgb(12, 34, 56)" and estilo["fs"] == "17px", estilo
        screenshot("ui-01-assistente.png"); ev["passos"].append("assistente 1/4: Slicer, impressora e bico detetados")
        jsclick(drv.find_element(By.ID, "btn-wizard-passo1")); time.sleep(0.7)
        w.until(lambda d: d.find_element(By.ID, "btn-wizard-passo2")); jsclick(drv.find_element(By.ID, "btn-wizard-passo2")); time.sleep(0.7)
        w.until(lambda d: d.find_element(By.ID, "btn-ia-saltar")); jsclick(drv.find_element(By.ID, "btn-ia-saltar")); time.sleep(0.7)
        w.until(lambda d: d.find_element(By.ID, "btn-wizard-comecar")); jsclick(drv.find_element(By.ID, "btn-wizard-comecar")); time.sleep(0.8)
        w.until(lambda d: "oculto" not in d.find_element(By.ID, "tela-inicio").get_attribute("class"))
        logs_verificar(); ev["passos"].append("assistente concluído (IA saltada; só regras)")

        # Avançado: 8 abas, incluindo IA e Ligações.
        jsclick(drv.find_element(By.ID, "btn-avancado")); time.sleep(0.8)
        w.until(lambda d: "oculto" not in d.find_element(By.ID, "tela-avancado").get_attribute("class"))
        abas = [x.get_attribute("id") for x in drv.find_elements(By.CSS_SELECTOR, '[role="tab"]')]
        assert abas == ["tab-slots", "tab-calibracoes", "tab-regras", "tab-ia", "tab-maquina", "tab-ligacoes", "tab-historico", "tab-dados"], abas
        for tab in ("tab-ia", "tab-ligacoes"):
            jsclick(drv.find_element(By.ID, tab)); time.sleep(1.0)
            texto = drv.find_element(By.ID, "tela-avancado").text
            assert len(texto) > 200, (tab, texto[:200])
            screenshot("ui-02-avancado-" + tab.replace("tab-", "") + ".png")
        ev["passos"].append("Avançado: 8 abas; IA e Ligações renderizam")
        jsclick(drv.find_element(By.ID, "btn-avancado-voltar")); time.sleep(0.8)
        w.until(lambda d: "oculto" not in d.find_element(By.ID, "tela-inicio").get_attribute("class"))

        # Ficheiro e revisão.
        ficheiro = RAIZ / "amostras" / "cubo.stl"
        h_antes = hashlib.sha256(ficheiro.read_bytes()).hexdigest()
        drv.find_element(By.ID, "ficheiro").send_keys(str(ficheiro)); time.sleep(0.8)
        w.until(lambda d: d.find_element(By.ID, "btn-rever").get_attribute("disabled") is None)
        jsclick(drv.find_element(By.ID, "btn-rever"))
        w.until(lambda d: d.find_element(By.ID, "btn-confirmar-revisao")); time.sleep(0.8)
        txt_rev = drv.find_element(By.TAG_NAME, "body").text
        assert "O que muda no ficheiro" in txt_rev and "MOTIVO" in txt_rev, txt_rev[:800]
        screenshot("ui-03-revisao.png"); ev["passos"].append("Revisão com alterações, atual/proposto/motivo e comparação")

        # Confirmar → aplicar → validar → abrir.
        jsclick(drv.find_element(By.ID, "btn-confirmar-revisao"))
        fim = time.time() + 180; body = ""
        while time.time() < fim:
            time.sleep(1)
            try:
                body = drv.find_element(By.TAG_NAME, "body").text
            except Exception:
                continue
            if "Pronto para fatiar no slicer" in body or "A validação não passou" in body or "Ficheiro criado, sem validação" in body:
                break
        assert "Pronto para fatiar no slicer" in body, body[:1200]
        assert "slicer aberto" in body.lower() and "Nunca imprimi" in body, body[:1200]
        screenshot("ui-04-resultado.png")
        logs_verificar(); ev["passos"].append("Confirmar criou ficheiro novo, validou com fatiamento real e abriu o slicer")
        assert hashlib.sha256(ficheiro.read_bytes()).hexdigest() == h_antes
        ev["passos"].append("Original do teste não foi alterado")

        # Modal MCP de alteração de slots (pedido local, como o MCP o escreve).
        os.environ["PREPARAR3MF_DADOS"] = str(dados)
        sys.path.insert(0, str(RAIZ))
        from servidor import pendentes
        atuais = json.loads((dados / "slots.json").read_text(encoding="utf-8"))
        propostos = [dict(s) for s in atuais]
        propostos[1]["marca"] = "Anycubic"; propostos[1]["material"] = "PETG"
        pedido = pendentes.novo("alterar_slots", {
            "slots": propostos,
            "alteracoes": [
                {"slot": 2, "campo": "marca", "de": atuais[1].get("marca", ""), "para": "Anycubic", "motivo": "bobina nova"},
                {"slot": 2, "campo": "material", "de": atuais[1].get("material", ""), "para": "PETG", "motivo": "bobina nova"},
            ],
            "avisos": [{"codigo": "calibracao-inativa", "nivel": "aviso", "mensagem": "O slot 2 tem uma calibração ativa que deixará de ser usada."}],
        }, origem="MCP")
        w.until(lambda d: d.find_element(By.ID, "btn-pendente-confirmar")); time.sleep(0.5)
        txt_modal = drv.find_element(By.ID, "modal-pendente").text
        for esperado in ("Pedido de um assistente ligado por MCP", "ATUAL", "PROPOSTO", "MOTIVO", "bobina nova"):
            assert esperado.upper() in txt_modal.upper(), (esperado, txt_modal[:800])
        screenshot("ui-05-pendente-mcp.png")
        jsclick(drv.find_element(By.ID, "btn-pendente-confirmar")); time.sleep(2)
        slots_depois = json.loads((dados / "slots.json").read_text(encoding="utf-8"))
        assert slots_depois[1]["marca"] == "Anycubic" and slots_depois[1]["material"] == "PETG"
        ev["passos"].append("Modal MCP mostrou atual→proposto→motivo; Confirmar guardou os slots")
        logs_verificar()
        ev["ok"] = True
        ev["slicer_aberto"] = True
        print(json.dumps(ev, ensure_ascii=False, indent=2))
        EVID.mkdir(parents=True, exist_ok=True)
        EVID.joinpath("evidencias-ui.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
        return 0
    except Exception as e:
        ev["erro"] = f"{type(e).__name__}: {e}"
        try:
            if drv is not None:
                drv.save_screenshot(str(EVID / "ui" / "ui-erro.png"))
                ev["logs"] = drv.get_log("browser")[-8:]
        except Exception:
            pass
        EVID.mkdir(parents=True, exist_ok=True)
        EVID.joinpath("evidencias-ui.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(ev, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    finally:
        try:
            if drv is not None:
                drv.quit()
        except Exception:
            pass
        try:
            proc.terminate(); proc.wait(timeout=8)
        except Exception:
            try: proc.kill()
            except Exception: pass
        # Fecha só as janelas do Slicer Next abertas por este teste.
        tempo = time.time() + 10
        while time.time() < tempo:
            novatos = _slicer_pids() - slicer_antes
            if novatos:
                break
            time.sleep(0.5)
        if novatos and not args.sem_fechar_slicer:
            for pid in novatos:
                try:
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                except Exception:
                    pass
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
