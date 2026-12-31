"""Entrada do Preparar 3MF 0.8.0 (janela + servidor local).

Duplo clique: garante os dados ao lado do programa, migra os dados antigos na
primeira abertura, arranca o servidor em 127.0.0.1 e abre a janela no browser
do sistema com um perfil isolado em ``dados/navegador``. Não abre o Slicer, não
fatia ao arrancar e nunca envia nada para a impressora.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path


def _erro_arranque(msg: str) -> None:
    try:
        if os.name == "nt" and getattr(sys, "frozen", False):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, msg, "Preparar 3MF", 0x10)
            return
    except Exception:
        pass
    print(msg, file=sys.stderr)


def _gravar_url_file(caminho: str, url: str) -> Path:
    """Grava o URL de arranque (contém token) de forma atómica.

    O URL é escrito num temporário na mesma pasta, sincronizado, com permissões
    0600 em POSIX, e só depois substitui o destino com ``os.replace``. No
    Windows ``os.chmod`` não restringe ACLs: a confidencialidade do ficheiro
    depende da ACL da pasta indicada pelo utilizador (por omissão, a pasta de
    dados ao lado do executável). O ficheiro nunca é criado por omissão e deve
    ser apagado depois de ser usado.
    """
    uf = Path(caminho).expanduser().resolve()
    uf.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=uf.name + ".", suffix=".tmp", dir=str(uf.parent))
    tmp_path = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write((url or "") + "\n")
            f.flush()
            os.fsync(f.fileno())
        if os.name != "nt":
            os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, uf)
        if os.name != "nt":
            try:
                os.chmod(uf, 0o600)
            except OSError:
                pass
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise
    return uf


def _token_sessao(s) -> str:
    """Token que identifica esta instância em ``sessao.json`` (descoberta)."""
    return str(getattr(s, "token_descoberta", "") or getattr(s, "token", "") or "")


def _despertar_servidor(porta: int, token: str, timeout: float = 30.0) -> dict:
    """Pede ao servidor vivo que reabra a janela (sem token de confirmação)."""
    import http.client
    import json
    from urllib.parse import quote

    c = None
    try:
        c = http.client.HTTPConnection("127.0.0.1", int(porta), timeout=timeout)
        c.request("POST", "/api/despertar", body=b"{}", headers={
            "Content-Type": "application/json",
            "Cookie": "p3mf_token=" + quote(token, safe=""),
            "X-Preparar3mf": "1",
            "Origin": f"http://127.0.0.1:{int(porta)}",
        })
        r = c.getresponse()
        corpo = r.read(1024 * 1024)
        if r.status != 200:
            return {"ok": False, "status": r.status}
        obj = json.loads(corpo.decode("utf-8"))
        if not isinstance(obj, dict) or not obj.get("ok"):
            return {"ok": False, "status": r.status}
        return {"ok": True, **obj}
    except (OSError, ValueError, http.client.HTTPException):
        return {"ok": False}
    finally:
        if c is not None:
            try:
                c.close()
            except OSError:
                pass


def _esperar_com_janela(srv, janela: dict, navegador_mod, url: str = "") -> None:
    """Mantém o servidor enquanto a janela do browser existir.

    Se a janela for fechada (ou o browser desaparecer), encerra o servidor
    local para não deixar um processo órfão no Gestor de Tarefas. Quando o
    browser não devolve PID (ex.: fallback do sistema), mantém o comportamento
    antigo de esperar apenas pelo servidor.
    """
    try:
        pid = int(janela.get("pid") or 0) if isinstance(janela, dict) else 0
    except (TypeError, ValueError):
        pid = 0
    perfil = str(janela.get("perfil") or "") if isinstance(janela, dict) else ""
    exe = str(janela.get("exe") or "") if isinstance(janela, dict) else ""
    usar_perfil = bool(perfil and exe and hasattr(navegador_mod, "janela_da_app_visivel"))
    if pid <= 0 and not usar_perfil:
        srv.esperar()
        return
    try:
        while True:
            fio = getattr(srv, "thread", None)
            if fio is not None and not fio.is_alive():
                break
            try:
                if usar_perfil:
                    viva = navegador_mod.janela_da_app_visivel(perfil, exe, url, pid)
                else:
                    viva = navegador_mod.janela_visivel(pid)
                if not viva:
                    break
            except Exception:
                # Se não for possível consultar a janela, continua a servir em
                # vez de encerrar por engano.
                time.sleep(0.5)
                continue
            time.sleep(0.4)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            srv.parar()
        except Exception:
            pass
        try:
            if not usar_perfil and pid > 0:
                navegador_mod.encerrar_browser(pid, espera=1.5)
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="Preparar3MF", description="Preparar 3MF/STL para impressoras Anycubic compatíveis (por omissão Kobra S1 Max + ACE 2 Pro)")
    parser.add_argument("--port", type=int, default=0, help="Porta local (0 = escolher uma livre)")
    parser.add_argument("--sem-browser", action="store_true", help="Não abrir a janela automática (mostra o URL; testes/diagnóstico)")
    parser.add_argument("--sem-reutilizar", action="store_true", help="Criar um servidor novo mesmo que já exista uma janela aberta")
    parser.add_argument("--dados", default="", help="Pasta de dados alternativa (por omissão, dados ao lado do executável)")
    parser.add_argument("--migrar-de", default="", help="Pasta de dados antiga a migrar se a pasta nova estiver vazia")
    parser.add_argument("--forcar-migracao", action="store_true", help="Substituir a configuração da pasta nova pelos dados da origem indicada")
    parser.add_argument("--url-file", default="", help="Só para testes/diagnóstico: gravar o URL de arranque (contém token) num ficheiro indicado")
    parser.add_argument("--versao", action="store_true", help="Mostrar versão")
    args = parser.parse_args(argv)

    if args.dados:
        os.environ["PREPARAR3MF_DADOS"] = str(Path(args.dados).expanduser().resolve())
    rooth = Path(__file__).resolve().parent
    if str(rooth) not in sys.path:
        sys.path.insert(0, str(rooth))

    # OPS-02: a consulta de versão é só leitura — nada de dados, tmp ou locks.
    if args.versao:
        from motor import VERSAO
        print(f"Preparar 3MF {VERSAO}")
        return 0

    # Redireciona temporários para dados/tmp o mais cedo possível.
    from motor.caminhos import configurar_temporarios, dados_dir
    configurar_temporarios()

    try:
        from servidor import assistente, navegador, pendentes, sessao
        from servidor.migracao import migrar_dados
        from servidor.http import ServidorLocal

        reutilizar = not args.sem_browser and not args.sem_reutilizar

        def _arrancar(escrever_sessao: bool):
            assistente.aplicar_ambiente()
            rel = migrar_dados(args.migrar_de or None, forcar=args.forcar_migracao)
            if rel.get("modo") == "migracao":
                try:
                    (dados_dir() / "logs").mkdir(parents=True, exist_ok=True)
                    with (dados_dir() / "logs" / "arranque.log").open("a", encoding="utf-8") as f:
                        f.write(f"migracao: origem={rel.get('origem')} tipo={rel.get('origem_tipo')} slots={rel.get('slots')} calibracoes={rel.get('calibracoes')} historico={bool((rel.get('historico') or {}).get('copiado'))}\n")
                except OSError:
                    pass
            pendentes.limpar_expirados()
            s = ServidorLocal(port=args.port, abrir_browser=False)
            s.iniciar(abrir=False)
            if escrever_sessao:
                tok = _token_sessao(s)
                if hasattr(sessao, "escrever_descoberta") and getattr(s, "token_descoberta", None):
                    sessao.escrever_descoberta(s.porta, s.token_descoberta)
                else:
                    # Compatibilidade com servidores simulados/fixtures antigos.
                    sessao.escrever(s.porta, tok)
            if args.url_file:
                # Pedido explícito de teste/diagnóstico. O ficheiro contém o token
                # de sessão; nunca é criado por omissão, nunca vai para logs e
                # deve ser apagado no fim.
                try:
                    _gravar_url_file(args.url_file, s.url_arranque)
                except Exception:
                    if escrever_sessao:
                        sessao.remover(porta=s.porta, token=_token_sessao(s), pid=os.getpid())
                    raise
            return s

        def _remover_sessao_obsoleta() -> None:
            # Remove só a sessão obsoleta que foi lida, nunca uma sessão nova
            # escrita entretanto por outra instância.
            stale = sessao.ler()
            if stale is not None:
                sessao.remover(porta=stale.get("porta"), token=sessao.token_descoberta(stale),
                               pid=stale.get("pid"))

        def _remover_sessao_do_servidor(s) -> None:
            # Só remove sessao.json se porta, token e PID forem os desta instância.
            try:
                with sessao.lock_instancia(timeout=5.0, descricao="encerramento da aplicação"):
                    sessao.remover(porta=s.porta, token=_token_sessao(s), pid=os.getpid())
            except Exception:
                sessao.remover(porta=s.porta, token=_token_sessao(s), pid=os.getpid())

        srv = None
        if not args.sem_browser:
            # CON-05: só uma instância normal decide/arranca/escreve sessao.json
            # de cada vez. O lock é libertado logo após o arranque/escrita.
            with sessao.lock_instancia(timeout=30.0):
                if reutilizar:
                    ativa = sessao.viva()
                    if ativa is not None:
                        if str(ativa.get("token") or ""):
                            # Sessão legada (schema 1): o ficheiro ainda tem o
                            # token de confirmação; reabre diretamente.
                            if args.url_file:
                                _gravar_url_file(args.url_file, sessao.url_arranque(ativa))
                            janela = navegador.abrir_janela(sessao.url_arranque(ativa))
                            ok = bool(janela.get("ok"))
                        else:
                            # Sessão atual: o token de confirmação está só na
                            # memória do servidor vivo; pedimos-lhe que reabra.
                            tok = sessao.token_descoberta(ativa)
                            res = _despertar_servidor(ativa.get("porta"), tok)
                            ok = bool(res.get("ok"))
                            if args.url_file:
                                _gravar_url_file(args.url_file, sessao.url(ativa))
                        if not ok:
                            _erro_arranque("Já existe uma janela do Preparar 3MF aberta, mas não consegui reabri-la. Fecha a janela antiga e abre o programa outra vez.")
                            return 1
                        return 0
                    _remover_sessao_obsoleta()
                srv = _arrancar(True)
        else:
            srv = _arrancar(False)

        if args.sem_browser:
            print("Preparar 3MF — página local protegida (abre este URL no browser; contém o token de sessão):")
            print(srv.url_arranque)
            print("Ctrl+C ou o botão «Sair» na página encerram o servidor.")
            srv.esperar()
            return 0
        try:
            janela = navegador.abrir_janela(srv.url_arranque)
            if not janela.get("ok"):
                _erro_arranque(
                    "O servidor local está pronto, mas não consegui abrir a janela do browser. "
                    + (str(janela.get("mensagem") or "") + " " if janela.get("mensagem") else "")
                    + "Abre o Edge/Chrome/Firefox e usa o URL local indicado em Avançado > Dados.")
                try:
                    srv.parar()
                except Exception:
                    pass
                return 1
            _esperar_com_janela(srv, janela, navegador, srv.url_arranque)
            return 0
        finally:
            _remover_sessao_do_servidor(srv)
    except OSError as e:
        _erro_arranque(f"Não foi possível arrancar o servidor local: {e}")
        return 1
    except Exception as e:
        _erro_arranque(f"Erro ao arrancar o Preparar 3MF: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
