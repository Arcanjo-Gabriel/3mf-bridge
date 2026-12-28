"""Entrada do Preparar 3MF 0.7.0 (janela + servidor local).

Duplo clique: garante os dados ao lado do programa, migra os dados antigos na
primeira abertura, arranca o servidor em 127.0.0.1 e abre a janela no browser
do sistema com um perfil isolado em ``dados/navegador``. Não abre o Slicer, não
fatia ao arrancar e nunca envia nada para a impressora.
"""

from __future__ import annotations

import argparse
import os
import sys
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

    # Redireciona temporários para dados/tmp o mais cedo possível.
    from motor.caminhos import configurar_temporarios, dados_dir, app_dir
    configurar_temporarios()
    from motor import VERSAO
    if args.versao:
        print(f"Preparar 3MF {VERSAO}")
        return 0

    try:
        from servidor import assistente, navegador, pendentes, sessao
        from servidor.migracao import migrar_dados
        from servidor.http import ServidorLocal

        reutilizar = not args.sem_browser and not args.sem_reutilizar
        if reutilizar:
            ativa = sessao.viva()
            if ativa is not None:
                if args.url_file:
                    uf = Path(args.url_file).expanduser().resolve()
                    uf.parent.mkdir(parents=True, exist_ok=True)
                    uf.write_text(sessao.url_arranque(ativa) + "\n", encoding="utf-8")
                janela = navegador.abrir_janela(sessao.url_arranque(ativa))
                if not janela.get("ok"):
                    _erro_arranque("Já existe uma janela do Preparar 3MF aberta, mas não consegui reabri-la. Fecha a janela antiga e abre o programa outra vez.")
                    return 1
                return 0
            sessao.remover()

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

        srv = ServidorLocal(port=args.port, abrir_browser=False)
        srv.iniciar(abrir=False)

        if not args.sem_browser:
            sessao.escrever(srv.porta, srv.token)
        if args.url_file:
            # Pedido explícito de teste/diagnóstico. O ficheiro contém o token de sessão;
            # nunca é criado por omissão, nunca vai para logs e deve ser apagado no fim.
            uf = Path(args.url_file).expanduser().resolve()
            uf.parent.mkdir(parents=True, exist_ok=True)
            uf.write_text(srv.url_arranque + "\n", encoding="utf-8")
            if os.name != "nt":
                try:
                    os.chmod(uf, 0o600)
                except OSError:
                    pass

        if args.sem_browser:
            print("Preparar 3MF — página local protegida (abre este URL no browser; contém o token de sessão):")
            print(srv.url_arranque)
            print("Ctrl+C ou o botão «Sair» na página encerram o servidor.")
        else:
            janela = navegador.abrir_janela(srv.url_arranque)
            if not janela.get("ok"):
                _erro_arranque("O servidor local está pronto, mas não consegui abrir a janela do browser. Abre o Edge/Chrome/Firefox e usa o URL local indicado em Avançado > Dados.")
        try:
            srv.esperar()
            return 0
        finally:
            if not args.sem_browser:
                sessao.remover()
    except OSError as e:
        _erro_arranque(f"Não foi possível arrancar o servidor local: {e}")
        return 1
    except Exception as e:
        _erro_arranque(f"Erro ao arrancar o Preparar 3MF: {type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
