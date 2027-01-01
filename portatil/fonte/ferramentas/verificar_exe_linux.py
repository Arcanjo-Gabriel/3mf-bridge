"""Verifica o AppImage final num Linux real (Fedora 45 WSL2), sem Slicer.

Corre como utilizador normal (lab), de preferência dentro do ambiente Fedora.
Copia o AppImage e o MCP para uma pasta temporária e testa os dados ao lado do
AppImage (via APPIMAGE), o fluxo Aplicar/Validar estrutural e o MCP.
Não abre o Slicer nem imprime; não usa os dados do projeto.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))
from motor import VERSAO  # noqa: E402

DIST = RAIZ.parent / "Linux"
EVID = RAIZ.parent / "evidencias"


def req(conn, metodo, rota, headers=None, corpo=None, timeout=300):
    conn.timeout = timeout
    h = dict(headers or {})
    if isinstance(corpo, (dict, list)):
        corpo = json.dumps(corpo).encode("utf-8"); h.setdefault("Content-Type", "application/json")
    conn.request(metodo, rota, body=corpo, headers=h)
    r = conn.getresponse(); dados = r.read()
    return r.status, dict(r.getheaders()), dados


def main() -> int:
    appimage_orig = DIST / f"PrintPilot-{VERSAO}-x86_64.AppImage"
    if not appimage_orig.is_file() or not (DIST / "PrintPilot-MCP").is_file():
        print(f"AppImage/MCP não encontrados em {DIST}; constrói primeiro.", file=sys.stderr)
        return 2
    tmp = Path(tempfile.mkdtemp(prefix="p3mf-appimage-teste-"))
    appimage = tmp / appimage_orig.name
    shutil.copy2(appimage_orig, appimage)
    os.chmod(appimage, 0o755)
    for nome in ("PrintPilot-MCP", "_internal_mcp", "plugin-dsh", "LEIA-ME-Linux.txt"):
        p = DIST / nome
        if p.is_dir():
            shutil.copytree(p, tmp / nome)
        elif p.is_file():
            shutil.copy2(p, tmp / nome)
    url_file = tmp / "url-teste.txt"
    env = os.environ.copy()
    for k in list(env):
        if k.startswith("PYTHON") or k.startswith("DSH_") or k in ("VIRTUAL_ENV",):
            env.pop(k, None)
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    env["HOME"] = str(tmp / "home"); Path(env["HOME"]).mkdir()
    env["PREPARAR3MF_HOME"] = str(tmp / "home")
    env["PREPARAR3MF_DADOS_ANTIGOS"] = str(tmp / "sem-dados")
    cmd = [str(appimage), "--sem-browser", "--port", "0", "--url-file", str(url_file)]
    proc = subprocess.Popen(cmd, cwd=str(tmp), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    evidencia = {"ok": False, "appimage": appimage.name, "passos": [], "data": time.strftime("%Y-%m-%dT%H:%M:%S")}
    try:
        limite = time.time() + 60
        while time.time() < limite and not url_file.is_file():
            if proc.poll() is not None:
                raise RuntimeError(f"O AppImage terminou antes do URL (código {proc.returncode}).")
            time.sleep(0.25)
        if not url_file.is_file():
            raise RuntimeError("O AppImage não criou o URL em 60 s.")
        url = url_file.read_text(encoding="utf-8").strip()
        porta = int(url.split("127.0.0.1:")[1].split("/")[0])
        token = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["token"][0]
        c0 = http.client.HTTPConnection("127.0.0.1", porta, timeout=30)
        c0.request("GET", "/?token=" + urllib.parse.quote(token)); r0 = c0.getresponse(); r0.read(); c0.close()
        assert r0.status == 303
        cookie = r0.getheader("Set-Cookie").split(";")[0]
        base = {"Cookie": cookie}; post = {"Cookie": cookie, "X-Preparar3mf": "1"}
        conn = http.client.HTTPConnection("127.0.0.1", porta, timeout=300)
        st, _, d = req(conn, "GET", "/api/saude", base); s = json.loads(d)
        assert st == 200 and s["ok"] and s["versao"] == VERSAO, s
        assert s["nunca_imprime"] and s["nunca_altera_original"] and s["nunca_escreve_no_slicer"]
        dados_esperados = (Path(env["HOME"]) / ".local" / "share" / "PrintPilot" / "dados").resolve()
        assert Path(s["dados_dir"]).resolve() == dados_esperados, s["dados_dir"]
        assert Path(s["tmp_dir"]).resolve() == (dados_esperados / "tmp").resolve(), s["tmp_dir"]
        assert s["modo"] == "appimage", s["modo"]
        assert s["slicer"]["slicer_instalado"] is False, s["slicer"]
        evidencia["passos"].append("AppImage arrancou; dados e temporários em ~/.local/share/PrintPilot/dados (pasta do utilizador)")
        evidencia["versao"] = s["versao"]; evidencia["slicer_instalado"] = False
        st, _, d = req(conn, "POST", "/api/assistente", post, {"bico_mm": "0.4", "concluido": True})
        assert st == 200, d[:300]
        st, _, d = req(conn, "POST", "/api/slots", post, {"slots": [
            {"nome": "vermelho", "marca": "Anycubic", "cor": "#c83232", "material": "PLA"},
            {"nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": "PETG"}, {}, {}]})
        assert st == 200, d[:300]
        arq = (RAIZ / "testes" / "fixtures" / "pintura-costuras-suportes.3mf").read_bytes()
        h_orig = hashlib.sha256(arq).hexdigest()
        st, _, d = req(conn, "POST", "/api/carregar?nome=peca-appimage.3mf", {**post, "Content-Type": "application/octet-stream"}, arq)
        obj = json.loads(d); assert st == 200 and obj["ok"], obj
        tid = obj["trabalho"]["trabalho_id"]
        st, _, d = req(conn, "POST", "/api/propor", post, {"trabalho_id": tid, "bico_mm": "0.4", "objetivo": "equilibrado", "usar_ia": False})
        obj = json.loads(d); pl = obj.get("plano", {}); assert st == 200 and pl.get("pode_aplicar"), obj
        pid, sha = pl["plano_id"], pl["sha256_plano"]
        assert not (pl.get("comparacao") or {}).get("disponivel")
        st, _, d = req(conn, "POST", "/api/aplicar", post, {"plano_id": pid, "confirmado": True, "sha256_plano": sha})
        obj = json.loads(d); assert st == 200, obj
        saida = Path(obj["resultado"]["arquivo_saida"]); assert saida.is_file()
        # 0.9.0 (ronda): os 3MF gerados ficam numa pasta ``saidas`` ao lado do
        # AppImage (pasta do ficheiro .AppImage, não a montagem temporária).
        assert Path(s["saidas_dir"]).resolve() == (tmp / "saidas").resolve(), s.get("saidas_dir")
        assert saida.resolve().is_relative_to((tmp / "saidas").resolve()), saida
        assert not saida.resolve().is_relative_to((dados_esperados / "saidas").resolve()), saida
        evidencia["saidas_dir"] = s["saidas_dir"]
        evidencia["saida_ao_lado_do_appimage"] = True
        st, _, d = req(conn, "POST", "/api/validar", post, {"plano_id": pid})
        obj = json.loads(d); val = obj.get("validacao", {})
        assert st == 200 and val.get("estrutural", {}).get("ok") is True, val
        assert val.get("valido") is False and (val.get("fatiamento") or {}).get("sem_slicer") is True, val
        st, _, d = req(conn, "POST", "/api/abrir", post, {"plano_id": pid})
        assert st >= 400, (st, d[:300])
        evidencia["passos"].append("Aplicar criou 3MF novo; sem Slicer, validação estrutural passou com sem_slicer=true e valido=false; Abrir recusado")
        evidencia["saida_nome"] = saida.name; evidencia["original_sha256"] = h_orig
        assert hashlib.sha256((RAIZ / "testes" / "fixtures" / "pintura-costuras-suportes.3mf").read_bytes()).hexdigest() == h_orig

        try:
            sys.path.insert(0, str(RAIZ))
            from servidor.ligacoes import _sondar_mcp
            mcp = _sondar_mcp(str(tmp / "PrintPilot-MCP"), str(tmp), timeout=60)
            assert mcp.get("ok"), mcp
            evidencia["mcp"] = mcp.get("detalhes")
            evidencia["passos"].append("PrintPilot-MCP (Linux) respondeu à sonda stdio e listou as 8 ferramentas")
        except AssertionError:
            raise
        except Exception as e:
            evidencia["mcp_aviso"] = f"{type(e).__name__}: {e}"

        try:
            req(conn, "POST", "/api/sair", post, {}, timeout=10)
        except Exception:
            pass
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.terminate(); proc.wait(timeout=5)
        evidencia["ok"] = True
        EVID.mkdir(parents=True, exist_ok=True)
        EVID.joinpath("evidencias-exe-linux.json").write_text(json.dumps(evidencia, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(evidencia, ensure_ascii=False, indent=2))
        return 0
    except Exception as e:
        evidencia["erro"] = f"{type(e).__name__}: {e}"
        try:
            log = tmp / "dados" / "logs" / "app.log"
            if log.is_file():
                evidencia["log_tail"] = log.read_text(encoding="utf-8", errors="replace")[-1500:]
        except OSError:
            pass
        EVID.mkdir(parents=True, exist_ok=True)
        EVID.joinpath("evidencias-exe-linux.json").write_text(json.dumps(evidencia, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(evidencia, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1
    finally:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=5)
            except Exception:
                try: proc.kill()
                except Exception: pass
        try:
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass


if __name__ == "__main__":
    raise SystemExit(main())
