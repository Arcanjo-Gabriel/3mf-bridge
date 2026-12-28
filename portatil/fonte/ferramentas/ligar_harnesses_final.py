"""Uso único: instala as ligações reais no perfil do utilizador com o EXE final.

Arranca o ``Preparar3MF.exe`` final na pasta de entrega (com os dados ao lado),
sem browser, e usa a API local autenticada para Ligar ao DSH, Claude Code e
Antigravity. O agente não deve correr isto em testes automáticos: altera os
perfis reais (com backup em dados/backups/ligacoes). Guarda a evidência em
``portatil/evidencias/evidencias-ligacoes.json``.
"""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PORTATIL = RAIZ.parent
EXE = PORTATIL / "Windows" / "Preparar3MF" / "Preparar3MF.exe"
EVID = PORTATIL / "evidencias"
APP_DIR = EXE.parent


def req(conn, metodo, rota, headers=None, corpo=None, timeout=300):
    conn.timeout = timeout
    h = dict(headers or {})
    if isinstance(corpo, (dict, list)):
        corpo = json.dumps(corpo).encode("utf-8"); h.setdefault("Content-Type", "application/json")
    conn.request(metodo, rota, body=corpo, headers=h)
    r = conn.getresponse(); dados = r.read()
    return r.status, dict(r.getheaders()), dados


def main() -> int:
    if not EXE.is_file():
        print(f"EXE final não encontrado: {EXE}", file=sys.stderr); return 2
    # Limpa apenas temporários de arranque antigos; nunca apaga dados.
    url_file = Path(tempfile.mkdtemp(prefix="p3mf-lig-final-")) / "url.txt"
    proc = subprocess.Popen([str(EXE), "--sem-browser", "--url-file", str(url_file)], cwd=str(APP_DIR),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ev = {"ok": False, "data": time.strftime("%Y-%m-%dT%H:%M:%S"), "exe": str(EXE), "ligacoes": {}}
    try:
        limite = time.time() + 90
        while time.time() < limite and not url_file.is_file():
            if proc.poll() is not None:
                raise RuntimeError(f"O EXE terminou antes do URL (código {proc.returncode}).")
            time.sleep(0.25)
        if not url_file.is_file():
            raise RuntimeError("O EXE não criou o URL em 90 s.")
        url = url_file.read_text(encoding="utf-8").strip()
        porta = int(url.split("127.0.0.1:")[1].split("/")[0])
        token = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["token"][0]
        c0 = http.client.HTTPConnection("127.0.0.1", porta, timeout=30)
        c0.request("GET", "/?token=" + urllib.parse.quote(token)); r0 = c0.getresponse(); r0.read(); c0.close()
        assert r0.status == 303
        cookie = r0.getheader("Set-Cookie").split(";")[0]
        post = {"Cookie": cookie, "X-Preparar3mf": "1"}; base_h = {"Cookie": cookie}
        conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=300)
        st, _, d = req(conn, "GET", "/api/saude", base_h); saude = json.loads(d)
        assert st == 200 and saude["versao"] == "0.7.0", saude
        ev["dados_dir"] = saude["dados_dir"]; ev["migracao"] = json.loads(req(conn, "GET", "/api/migracao", base_h)[2]).get("migracao")
        ev["assistente_concluido"] = saude.get("assistente_concluido")
        for harness in ("dsh", "claude", "antigravity"):
            st, _, d = req(conn, "POST", "/api/ligacoes", post, {"harness": harness, "acao": "ligar", "confirmar": True})
            obj = json.loads(d)
            ev["ligacoes"][harness] = obj
            print(harness, "->", st, (obj.get("resultado") or {}).get("ok"), (obj.get("resultado") or {}).get("mensagem", "")[:220])
        st, _, d = req(conn, "GET", "/api/ligacoes", base_h); ev["estado"] = json.loads(d)
        try:
            req(conn, "POST", "/api/sair", post, {}, timeout=15)
        except Exception:
            pass
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.terminate(); proc.wait(timeout=5)
        ev["ok"] = all((x.get("resultado") or {}).get("ok") for x in ev["ligacoes"].values())
        EVID.mkdir(parents=True, exist_ok=True)
        EVID.joinpath("evidencias-ligacoes.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": ev["ok"], "assistente_concluido": ev["assistente_concluido"], "dados_dir": ev["dados_dir"],
                          "ligacoes": {k: {"ok": (v.get("resultado") or {}).get("ok"), "teste": (v.get("resultado") or {}).get("teste", {}).get("ok")} for k, v in ev["ligacoes"].items()}}, ensure_ascii=False, indent=2))
        return 0 if ev["ok"] else 1
    except Exception as e:
        ev["erro"] = f"{type(e).__name__}: {e}"
        EVID.mkdir(parents=True, exist_ok=True)
        EVID.joinpath("evidencias-ligacoes.json").write_text(json.dumps(ev, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(ev, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    finally:
        if proc.poll() is None:
            try:
                proc.terminate(); proc.wait(timeout=8)
            except Exception:
                try: proc.kill()
                except Exception: pass
        try:
            url_file.parent.rmdir()
        except OSError:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
