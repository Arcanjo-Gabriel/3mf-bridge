"""Testes de caracterização/correção do ciclo local pós-revisão 8 (0.7.1).

Estes testes fixam o contrato corrigido. Contra a fonte 0.7.1 original, os
testes de A1–A4 falham nos pontos confirmados pelo relatório
REVISAO-CODIGO-0.7.1.md; depois das correções passam.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import copiar_dados_base, preparar_ambiente  # noqa: E402

from motor.erros import ErroPreparacao  # noqa: E402

NS_3MF = 'xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02"'
CONTENT_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
    "</Types>"
)
RELS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Target="/3D/3dmodel.model" Id="rel0" '
    'Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/></Relationships>'
)


def _modelo_cubo(extra_antes: str = "", atributo_nome: str = "") -> str:
    vertices = (
        '<vertex x="0" y="0" z="0"/><vertex x="10" y="0" z="0"/>'
        '<vertex x="10" y="10" z="0"/><vertex x="0" y="10" z="0"/>'
        '<vertex x="0" y="0" z="10"/><vertex x="10" y="0" z="10"/>'
        '<vertex x="10" y="10" z="10"/><vertex x="0" y="10" z="10"/>'
    )
    triangulos = (
        '<triangle v1="0" v2="2" v3="1"/><triangle v1="0" v2="3" v3="2"/>'
        '<triangle v1="4" v2="5" v3="6"/><triangle v1="4" v2="6" v3="7"/>'
        '<triangle v1="0" v2="1" v3="5"/><triangle v1="0" v2="5" v3="4"/>'
        '<triangle v1="1" v2="2" v3="6"/><triangle v1="1" v2="6" v3="5"/>'
        '<triangle v1="2" v2="3" v3="7"/><triangle v1="2" v2="7" v3="6"/>'
        '<triangle v1="3" v2="0" v3="4"/><triangle v1="3" v2="4" v3="7"/>'
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>' + extra_antes +
        f'<model unit="millimeter" {NS_3MF} {atributo_nome}><resources>'
        '<object id="1" type="model" name="cubo"><mesh>'
        f"<vertices>{vertices}</vertices><triangles>{triangulos}</triangles>"
        "</mesh></object></resources><build><item objectid=\"1\"/></build></model>"
    )


def _escrever_3mf(caminho: Path, modelo: str, extras: dict[str, bytes | str] | None = None,
                  entradas_extra: int = 0) -> None:
    with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", CONTENT_TYPES)
        z.writestr("_rels/.rels", RELS)
        z.writestr("3D/3dmodel.model", modelo)
        for nome, conteudo in (extras or {}).items():
            z.writestr(nome, conteudo)
        for i in range(entradas_extra):
            z.writestr(f"fill/{i:05d}.txt", b"x")


def _cubo_malha_20():
    from motor.malha import normalizar

    v = [(0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0),
         (0, 0, 20), (20, 0, 20), (20, 20, 20), (0, 20, 20)]
    f = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
         (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]
    return normalizar(v, f)


class A1LeitoresSeguros(unittest.TestCase):
    """A1: os leitores alternativos aplicam os mesmos limites do leitor principal."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="p3mf-a1-")
        cls.base = Path(cls._tmp.name)
        # ZIP bomba: membro XML com ~24 MiB de comentário comprimido muito bem.
        cls.bomba = cls.base / "bomba.3mf"
        _escrever_3mf(cls.bomba, _modelo_cubo(extra_antes="<!--" + ("A" * (24 * 1024 * 1024)) + "-->"))
        # 5004 entradas: acima do limite de 5000.
        cls.muitas_entradas = cls.base / "muitas-entradas.3mf"
        _escrever_3mf(cls.muitas_entradas, _modelo_cubo(), entradas_extra=5001)
        # DTD/ENTITY depois de 2 MB de comentário incompressível (não é ZIP bomba).
        cls.dtd = cls.base / "dtd.3mf"
        comentario = "<!--" + os.urandom(1_100_000).hex() + "-->"
        doctype = '<!DOCTYPE model [<!ENTITY bomba "x">]>'
        _escrever_3mf(
            cls.dtd,
            _modelo_cubo(extra_antes=comentario + doctype, atributo_nome='nome="&bomba;"'),
        )
        cls.stl_ascii = cls.base / "cubo.stl"
        cls.stl_ascii.write_text(
            "solid cubo\n"
            "facet normal 0 0 1\n outer loop\n"
            "  vertex 0 0 0\n  vertex 10 0 0\n  vertex 10 10 0\n"
            " endloop\nendfacet\n"
            "facet normal 0 0 1\n outer loop\n"
            "  vertex 0 0 0\n  vertex 10 10 0\n  vertex 0 10 0\n"
            " endloop\nendfacet\n"
            "facet normal 0 0 1\n outer loop\n"
            "  vertex 0 0 10\n  vertex 10 0 10\n  vertex 10 10 10\n"
            " endloop\nendfacet\n"
            "facet normal 0 0 1\n outer loop\n"
            "  vertex 0 0 10\n  vertex 10 10 10\n  vertex 0 10 10\n"
            " endloop\nendfacet\n"
            "endsolid cubo\n",
            encoding="utf-8",
        )
        # Executa o reprodutor da revisão: o leitor principal deve continuar a recusar.
        cls.protocolo = "ok"

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_leitor_principal_recusa_os_tres_ficheiros(self):
        from motor.analisar import _ler_zip

        for caminho in (self.bomba, self.muitas_entradas):
            with self.subTest(caminho=caminho.name):
                with self.assertRaises(ErroPreparacao):
                    _ler_zip(caminho)
        with zipfile.ZipFile(self.dtd) as z:
            with self.assertRaises(ErroPreparacao):
                from motor.analisar import _ler_xml
                _ler_xml(z, z.getinfo("3D/3dmodel.model"))

    def test_divisivel_recusa_bomba_entradas_e_dtd(self):
        from motor.pintura3mf import ler_3mf_divisivel
        from motor.malha import ler_malha

        for caminho in (self.bomba, self.muitas_entradas, self.dtd):
            for leitor in (ler_3mf_divisivel, ler_malha):
                with self.subTest(caminho=caminho.name, leitor=leitor.__name__):
                    with self.assertRaises(ErroPreparacao):
                        leitor(caminho)

    def test_suportes_recusam_bomba_entradas_e_dtd(self):
        from motor.suportes import diagnosticar_suportes, triangulos_3mf

        for caminho in (self.bomba, self.muitas_entradas, self.dtd):
            with self.subTest(caminho=caminho.name):
                with self.assertRaises(ErroPreparacao):
                    triangulos_3mf(caminho)
                with self.assertRaises(ErroPreparacao):
                    diagnosticar_suportes(str(caminho), "0.4", "funcional", "Anycubic Kobra S1 Max")

    def test_planear_recusa_bomba_e_entradas_em_trabalho_real(self):
        from servidor import divisao

        for caminho in (self.bomba, self.muitas_entradas, self.dtd):
            with self.subTest(caminho=caminho.name):
                dados = preparar_ambiente("p3mf-a1-plano-")
                tid = "33333333-3333-3333-3333-333333333333"
                pasta = dados / "trabalhos" / tid
                pasta.mkdir(parents=True)
                shutil.copy2(caminho, pasta / caminho.name)
                with self.assertRaises(ErroPreparacao):
                    divisao.planear({
                        "trabalho_id": tid, "eixo": "z", "posicao_mm": 5,
                        "bico_mm": "0.4", "objetivo": "funcional",
                    })

    def test_stl_ascii_respeita_limite_durante_leitura(self):
        import motor.limites as limites
        from motor import analisar, malha

        with patch.object(limites, "MAX_TRIANGULOS_STL", 3):
            with self.assertRaises(ErroPreparacao) as ctx:
                malha.ler_stl(self.stl_ascii)
            self.assertEqual(ctx.exception.codigo, "stl-gigante")
            with self.assertRaises(ErroPreparacao) as ctx:
                analisar._analisar_stl(self.stl_ascii)
            self.assertEqual(ctx.exception.codigo, "stl-gigante")

    def test_3mf_e_stl_validos_continuam_aceites(self):
        from motor.malha import ler_malha
        from motor.pintura3mf import ler_3mf_divisivel
        from motor.suportes import triangulos_3mf

        dados = preparar_ambiente("p3mf-a1-valido-")
        valido = dados / "valido.3mf"
        _escrever_3mf(valido, _modelo_cubo())
        m, meta = ler_3mf_divisivel(valido)
        self.assertEqual(len(m.triangulos), 12)
        self.assertEqual(meta["tipo"], "3mf")
        self.assertEqual(len(triangulos_3mf(valido)), 12)
        self.assertEqual(len(ler_malha(self.stl_ascii)[0].triangulos), 4)


class A2ProfundidadeConector(unittest.TestCase):
    """A2: profundidade pedida abaixo do mínimo geométrico é recusada, não aumentada."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="p3mf-a2-")
        cls.base = Path(cls._tmp.name)
        cls.stl = cls.base / "cubo20.stl"
        from motor.malha import escrever_stl

        escrever_stl(_cubo_malha_20(), cls.stl)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _cortar(self, tipo: str, profundidade: float, bico: str = "0.4"):
        from motor.divisao import analisar_corte

        opcoes = {
            "ativo": True, "tipo": tipo, "numero": 1, "diametro_mm": 3.0,
            "folga_mm": 0.2, "profundidade_mm": profundidade,
        }
        if tipo == "encaixe_L":
            opcoes.update({"comprimento_mm": 6.0, "espessura_mm": 1.5})
        if tipo == "cauda_andorinha":
            opcoes.update({"comprimento_mm": 6.0, "angulo_graus": 10.0})
        return analisar_corte(str(self.stl), "z", 10.0, opcoes, bico)["resultado"]

    def test_normalizar_rejeita_abaixo_do_minimo_absoluto(self):
        from motor.divisao import normalizar_conectores

        for valor in (0.5, 0.79):
            with self.subTest(valor=valor):
                with self.assertRaises(ErroPreparacao) as ctx:
                    normalizar_conectores({"profundidade_mm": valor})
                self.assertEqual(ctx.exception.codigo, "conectores-invalidos")
        self.assertEqual(normalizar_conectores({"profundidade_mm": 0.8})["profundidade_mm"], 0.8)

    def test_cinco_tipos_rejeitam_pedido_abaixo_do_minimo_do_bico(self):
        for tipo in ("pino", "cauda_andorinha", "encaixe_L", "iman", "parafuso"):
            minimo = 2.1 if tipo == "encaixe_L" else 0.8
            for valor in (0.5, 0.79, 0.8, 0.85, 2.0, 5.0, 9.0):
                with self.subTest(tipo=tipo, valor=valor):
                    if valor < minimo:
                        with self.assertRaises(ErroPreparacao) as ctx:
                            self._cortar(tipo, valor)
                        self.assertIn(ctx.exception.codigo, ("conectores-profundidade-invalida", "conectores-invalidos"))
                    else:
                        res = self._cortar(tipo, valor)
                        con = res["conectores"]
                        self.assertTrue(con["aplicados"], res.get("avisos"))
                        self.assertFalse(con["profundidade_ajustada"], con)
                        if tipo == "pino":
                            self.assertAlmostEqual(con["profundidade_pino_mm"], valor, places=2)
                        elif tipo in ("iman", "parafuso"):
                            self.assertAlmostEqual(con["profundidade_buraco_mm"], valor, places=2)
                        else:
                            self.assertAlmostEqual(con["profundidade_pino_mm"], valor, places=2)

    def test_bico_maior_aumenta_minimo_sem_ajustar_para_baixo(self):
        for tipo in ("pino", "cauda_andorinha", "encaixe_L", "iman", "parafuso"):
            with self.subTest(tipo=tipo):
                with self.assertRaises(ErroPreparacao) as ctx:
                    self._cortar(tipo, 0.85, bico="0.5")
                self.assertEqual(ctx.exception.codigo, "conectores-profundidade-invalida")


class A3MigracaoTransacional(unittest.TestCase):
    """A3 + MIG-02/03/04: staging, retoma, escritas atómicas e relatório verdadeiro."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-a3-")
        self.addCleanup(self.tmp.cleanup)
        # Normaliza o caminho temporário do Windows: em runners CI pode vir como
        # alias 8.3 (RUNNER~1) e o teste compara caminhos absolutos do mesmo plano.
        self.base = Path(self.tmp.name).resolve()
        self.origem = self.base / "antigo"
        copiar_dados_base(self.origem)
        self.destino = self.base / "novo"
        self.env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.destino),
            "PREPARAR3MF_DADOS_BASE": str(RAIZ / "dados-base"),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def _slots_custom(self, origem: Path, nome: str = "Slot preservado") -> None:
        slots = json.loads((origem / "slots.json").read_text(encoding="utf-8"))
        slots[0]["nome"] = nome
        (origem / "slots.json").write_text(json.dumps(slots, ensure_ascii=False) + "\n", encoding="utf-8")

    def test_falha_em_cada_escrita_nao_publica_parcial_e_retoma(self):
        from servidor import migracao

        for alvo in ("slots.json", "regras.yaml", "calibracoes.json", "ia_config.json"):
            with self.subTest(alvo=alvo):
                novo = self.base / f"destino-{alvo.replace('.', '-')}"
                origem = self.base / f"origem-{alvo.replace('.', '-')}"
                origem.mkdir()
                for nome in ("slots.json", "regras.yaml", "calibracoes.json"):
                    shutil.copy2(self.origem / nome, origem / nome)
                (origem / "ia_config.json").write_text(
                    json.dumps({"provider": "openai", "model": "gpt-5", "enabled": True}) + "\n",
                    encoding="utf-8",
                )
                original = migracao._escrever_atomico

                def falhar(p, texto, _alvo=alvo, _original=original):
                    if Path(p).name == _alvo:
                        raise OSError(f"falha simulada em {_alvo}")
                    return _original(p, texto)

                with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo)}), \
                        patch.object(migracao, "_escrever_atomico", side_effect=falhar):
                    with self.assertRaises(OSError):
                        migracao.migrar_dados(origem)
                self.assertFalse((novo / "migracao.json").exists())
                for obrigatorio in ("slots.json", "regras.yaml", "calibracoes.json"):
                    self.assertFalse((novo / obrigatorio).exists(), obrigatorio)
                with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(novo)}):
                    rel = migracao.migrar_dados(origem)
                self.assertEqual(rel["modo"], "migracao")
                self.assertTrue((novo / "migracao.json").is_file())
                for obrigatorio in ("slots.json", "regras.yaml", "calibracoes.json"):
                    self.assertTrue((novo / obrigatorio).is_file(), obrigatorio)

    def test_destino_parcial_e_retomado_sem_substituir_ficheiro_valido(self):
        from servidor import migracao

        self._slots_custom(self.origem, "Do antigo")
        self.destino.mkdir(parents=True)
        shutil.copy2(self.origem / "slots.json", self.destino / "slots.json")
        self._slots_custom(self.destino, "Do utilizador")
        rel = migracao.migrar_dados(self.origem)
        self.assertIn(rel["modo"], ("migracao", "recuperacao"))
        self.assertTrue(rel.get("recuperacao"))
        self.assertIn("slots.json", rel.get("preservados", []))
        slots = json.loads((self.destino / "slots.json").read_text(encoding="utf-8"))
        self.assertEqual(slots[0]["nome"], "Do utilizador")
        self.assertTrue((self.destino / "regras.yaml").is_file())
        self.assertTrue((self.destino / "calibracoes.json").is_file())
        self.assertTrue((self.destino / "migracao.json").is_file())
        # A chamada seguinte, já com conjunto completo, é dados-existentes.
        rel2 = migracao.migrar_dados(self.origem)
        self.assertEqual(rel2["modo"], "dados-existentes")

    def test_migracao_existente_e_forcar(self):
        from servidor import migracao

        self._slots_custom(self.origem, "Do antigo")
        rel = migracao.migrar_dados(self.origem)
        self.assertEqual(rel["modo"], "migracao")
        self._slots_custom(self.destino, "Do utilizador")
        rel2 = migracao.migrar_dados(self.origem)
        self.assertEqual(rel2["modo"], "dados-existentes")
        slots = json.loads((self.destino / "slots.json").read_text(encoding="utf-8"))
        self.assertEqual(slots[0]["nome"], "Do utilizador")
        rel3 = migracao.migrar_dados(self.origem, forcar=True)
        self.assertEqual(rel3["modo"], "migracao")
        slots = json.loads((self.destino / "slots.json").read_text(encoding="utf-8"))
        self.assertEqual(slots[0]["nome"], "Do antigo")
        self.assertTrue(Path(rel3["backup"]).is_dir())

    def test_openrouter_preservado_e_compativel_convertido(self):
        from servidor import migracao

        (self.origem / "ia_config.json").write_text(
            json.dumps({"provider": "openrouter", "model": "openai/gpt-4o-mini", "enabled": True}) + "\n",
            encoding="utf-8",
        )
        rel = migracao.migrar_dados(self.origem)
        cfg = json.loads((self.destino / "ia_config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["provider"], "openrouter")
        self.assertEqual(cfg["model"], "openai/gpt-4o-mini")
        self.assertIsNone(rel["ia"]["fornecedor_convertido"])
        self.assertIn("openrouter", migracao.PROVEDORES_VALIDOS)

    def test_origem_relativa_nao_corrompe_texto_benigno(self):
        from servidor import migracao

        # Prepara um histórico 0.4.0 e usa um caminho relativo para a origem.
        sub = self.base / "relativo"
        old = sub / "antigo"
        old.mkdir(parents=True)
        for nome in ("slots.json", "regras.yaml", "calibracoes.json"):
            shutil.copy2(self.origem / nome, old / nome)
        (old / "migracao.json").write_text('{"schema": 1}\n', encoding="utf-8")
        (old / "planos").mkdir()
        plano = {
            "plano_id": "44444444-4444-4444-4444-444444444444",
            "nota": "modelo antigo com aviso antigo",
            "saida_3mf": str(old / "saidas" / "x.3mf"),
            "_interno": {"caminho": str(old / "saidas" / "x.3mf"), "nota": "antigo"},
        }
        (old / "planos" / "p.json").write_text(json.dumps(plano, ensure_ascii=False), encoding="utf-8")
        destino = sub / "novo"
        anterior = os.getcwd()
        os.chdir(sub)
        self.addCleanup(os.chdir, anterior)
        with patch.dict(os.environ, {"PREPARAR3MF_DADOS": str(destino)}):
            rel = migracao.migrar_dados(Path("antigo"), forcar=True)
        self.assertEqual(rel["modo"], "migracao")
        salvo = json.loads((destino / "planos" / "p.json").read_text(encoding="utf-8"))
        self.assertEqual(salvo["nota"], "modelo antigo com aviso antigo")
        self.assertEqual(salvo["_interno"]["nota"], "antigo")
        self.assertEqual(salvo["saida_3mf"], str(destino / "saidas" / "x.3mf"))
        self.assertEqual(salvo["_interno"]["caminho"], str(destino / "saidas" / "x.3mf"))

    def test_bobina_preenche_so_campos_em_falta(self):
        from servidor.migracao import normalizar_calibracoes

        slots = [{"indice": 1, "nome": "slot-1", "marca": "SlotMarca", "cor": "#112233"}]
        casos = [
            ({}, {"bobina_marca": "SlotMarca", "bobina_cor": "#112233", "bobina_nome": "slot-1"}),
            ({"bobina_marca": "MarcaX"}, {"bobina_marca": "MarcaX", "bobina_cor": "#112233"}),
            ({"bobina_cor": "#abcdef"}, {"bobina_cor": "#abcdef", "bobina_marca": "SlotMarca"}),
            ({"bobina_marca": "MarcaX", "bobina_cor": "#abcdef"},
             {"bobina_marca": "MarcaX", "bobina_cor": "#abcdef"}),
        ]
        for extra, esperado in casos:
            with self.subTest(extra=extra):
                item = {"slot": 1, "material": "PLA", "bico_mm": "0.4", "impressora": "Anycubic Kobra S1 Max",
                        "temperatura_c": 200, "temperatura_primeira_camada_c": 200, "flow_ratio": 1.0,
                        "fluxo_maximo_mm3_s": 10, "pressure_advance": 0.0, "aceite": True,
                        "fonte": "teste", "data": "2026-12-28", **extra}
                saida, _ = normalizar_calibracoes([item], slots, "0.3.0")
                for campo, valor in esperado.items():
                    self.assertEqual(saida[0].get(campo), valor, campo)

    def test_escrita_atomica_nao_deixa_temporario(self):
        from servidor import migracao

        p = self.base / "x.json"
        migracao._escrever_atomico(p, '{"a": 1}\n')
        self.assertEqual(p.read_text(encoding="utf-8"), '{"a": 1}\n')
        self.assertEqual([q.name for q in p.parent.iterdir() if q.name.startswith("x.json.")], [])


class A4PedidosConcorrentes(unittest.TestCase):
    """A4: uma única execução, lock por pedido e terminais coerentes."""

    def setUp(self):
        self.dados = preparar_ambiente("p3mf-a4-")
        from servidor import pendentes

        self.pendentes = pendentes

    def _pedido(self, ttl: int = 900):
        from servidor import servico

        slots = servico.ler_slots()
        return self.pendentes.novo(
            "alterar_slots",
            {"slots": slots, "slots_sha256": servico.hash_slots(slots)},
            origem="teste", ttl_segundos=ttl,
        )

    def test_dois_confirmar_executam_acao_uma_vez(self):
        from servidor import servico

        pedido = self._pedido()
        entrou = threading.Event()
        liberar = threading.Event()
        chamadas = []
        original = servico.guardar_slots

        def guardar_lento(dados_slots):
            chamadas.append(1)
            entrou.set()
            liberar.wait(timeout=5)
            return original(dados_slots)

        resultados, erros = [], []

        def decidir():
            try:
                resultados.append(self.pendentes.decidir(pedido["id"], "confirmar"))
            except Exception as e:  # noqa: BLE001
                erros.append(e)

        with patch.object(servico, "guardar_slots", side_effect=guardar_lento):
            t1 = threading.Thread(target=decidir)
            t2 = threading.Thread(target=decidir)
            t1.start()
            self.assertTrue(entrou.wait(timeout=5))
            t2.start()
            time.sleep(0.25)
            liberar.set()
            t1.join(timeout=10)
            t2.join(timeout=10)
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(len(erros), 1)
        self.assertIsInstance(erros[0], ErroPreparacao)
        self.assertEqual(erros[0].codigo, "pedido-ja-respondido")
        self.assertEqual([r["estado"] for r in resultados], ["confirmado"])
        self.assertEqual(self.pendentes.obter(pedido["id"])["estado"], "confirmado")

    def test_expiracao_durante_execucao_nao_arquiva_estado_contrario(self):
        from servidor import servico

        pedido = self._pedido()
        caminho = self.dados / "pendentes" / (pedido["id"] + ".json")
        obj = json.loads(caminho.read_text(encoding="utf-8"))
        obj["expira_em"] = (datetime.now(timezone.utc) + timedelta(seconds=1.5)).isoformat()
        caminho.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        entrou = threading.Event()
        original = servico.guardar_slots

        def guardar_lento(dados_slots):
            entrou.set()
            time.sleep(2.2)
            return original(dados_slots)

        resultado = {}

        def decidir():
            resultado["r"] = self.pendentes.decidir(pedido["id"], "confirmar")

        with patch.object(servico, "guardar_slots", side_effect=guardar_lento):
            t = threading.Thread(target=decidir)
            t.start()
            self.assertTrue(entrou.wait(timeout=5))
            time.sleep(0.1)
            # listar e aguardar não podem expirar/arquivar durante a execução.
            self.assertNotIn(pedido["id"], {x["id"] for x in self.pendentes.listar()})
            aguardado = self.pendentes.aguardar(pedido["id"], timeout_s=5, intervalo=0.05, arquivar=False)
            t.join(timeout=10)
        self.assertEqual(aguardado["estado"], "confirmado")
        self.assertEqual(resultado["r"]["estado"], "confirmado")
        self.assertEqual(self.pendentes.obter(pedido["id"])["estado"], "confirmado")
        self.assertFalse((self.dados / "pendentes" / "arquivo" / (pedido["id"] + ".json")).exists())

    def test_recuperacao_de_execucao_interrompida(self):
        from servidor import servico

        pedido = self._pedido()
        caminho = self.dados / "pendentes" / (pedido["id"] + ".json")
        obj = json.loads(caminho.read_text(encoding="utf-8"))
        obj.update({"estado": "em_execucao", "iniciado_em": "2000-01-01T00:00:00+00:00"})
        caminho.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        with patch.object(servico, "guardar_slots", side_effect=AssertionError("não pode reexecutar")):
            resultado = self.pendentes.decidir(pedido["id"], "confirmar")
        self.assertEqual(resultado["estado"], "erro")
        self.assertEqual(resultado["resposta"]["codigo"], "execucao-interrompida")
        self.assertEqual(self.pendentes.obter(pedido["id"])["estado"], "erro")
        with self.assertRaises(ErroPreparacao) as ctx:
            self.pendentes.decidir(pedido["id"], "confirmar")
        self.assertEqual(ctx.exception.codigo, "pedido-ja-respondido")


class A5ReferenciaOficial(unittest.TestCase):
    """A5: referências novas exigem proveniência completa; legado fica marcado."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-a5-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.arquivo = self.base / "calibracoes.json"
        self.env = patch.dict(os.environ, {
            "DSH_3MF_CALIBRACOES": str(self.arquivo),
            "PREPARAR3MF_DADOS": str(self.base),
            "PREPARAR3MF_IGNORAR_SLICER": "1",
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def _referencia(self) -> dict:
        return {
            "slot": 1, "nome": "Referência PLA", "material": "PLA", "bico_mm": "0.4",
            "temperatura_c": 220, "temperatura_primeira_camada_c": 230, "flow_ratio": 0.98,
            "fluxo_maximo_mm3_s": 15, "pressure_advance": 0.034,
            "fonte": "Perfil oficial de teste", "data": "2026-12-28", "aceite": True,
            "bobina_marca": "Anycubic", "bobina_cor": "#000000", "origem": "referencia_oficial",
            "perfil_oficial": {
                "nome": "Perfil PLA 0.4", "material": "PLA", "bico_mm": "0.4",
                "impressora": "Anycubic Kobra S1 Max", "marca": "anycubic",
                "slicer": "Anycubic Slicer Next", "fonte_perfis": "perfis incluídos",
            },
        }

    def test_referencia_completa_e_aceite(self):
        from motor.calibracoes import guardar_calibracao

        item = guardar_calibracao(self._referencia())
        self.assertEqual(item["origem"], "referencia_oficial")
        self.assertNotIn("legado", item["perfil_oficial"])
        self.assertTrue(self.arquivo.is_file())

    def test_falta_de_cada_campo_de_proveniencia_e_rejeitada(self):
        from motor.calibracoes import guardar_calibracao

        for campo in ("nome", "material", "bico_mm", "impressora", "marca", "slicer", "fonte_perfis"):
            with self.subTest(campo=campo):
                dados = self._referencia()
                dados["perfil_oficial"].pop(campo)
                with self.assertRaises(ErroPreparacao) as ctx:
                    guardar_calibracao(dados)
                self.assertEqual(ctx.exception.codigo, "referencia-oficial-invalida")
                self.assertFalse(self.arquivo.exists())

    def test_divergencias_de_metadados_sao_rejeitadas(self):
        from motor.calibracoes import guardar_calibracao

        casos = {
            "material": "PETG", "bico_mm": "0.6",
            "impressora": "Bambu Lab A1", "marca": "bambu",
        }
        for campo, valor in casos.items():
            with self.subTest(campo=campo):
                dados = self._referencia()
                dados["perfil_oficial"][campo] = valor
                with self.assertRaises(ErroPreparacao) as ctx:
                    guardar_calibracao(dados)
                self.assertEqual(ctx.exception.codigo, "referencia-oficial-invalida")

    def test_legado_incompleto_nao_e_apagado_e_fica_marcado(self):
        import motor.calibracoes as calibracoes

        item = self._referencia()
        item["id"] = "legado-ref-1"
        item["perfil_oficial"] = {"nome": "Perfil antigo"}
        item["criado_em"] = "2026-01-01T00:00:00+00:00"
        self.arquivo.write_text(json.dumps({"schema": 3, "calibracoes": [item]}, ensure_ascii=False) + "\n",
                                encoding="utf-8")
        antes = self.arquivo.read_bytes()
        lista = calibracoes.listar_calibracoes()
        self.assertEqual(len(lista), 1)
        perfil = lista[0]["perfil_oficial"]
        self.assertTrue(perfil.get("legado"))
        self.assertIn("metadados", perfil.get("legado_motivo", ""))
        self.assertEqual(perfil["material"], "PLA")
        self.assertEqual(self.arquivo.read_bytes(), antes)


class A6SlotsSnapshot(unittest.TestCase):
    """A6: O snapshot dos slots no pedido MCP não pode sobrescrever alterações posteriores."""

    def setUp(self):
        self.dados = preparar_ambiente("p3mf-a6-")

    def _pedir(self, alteracoes, modificar=None):
        import mcp_servidor
        from servidor import pendentes

        vistos = {}

        def acordar(timeout_s=0.0):
            pedido = pendentes.listar()[-1]
            vistos["dados"] = dict(pedido["dados"])
            if modificar is not None:
                modificar()
            vistos["decisao"] = pendentes.decidir(pedido["id"], "confirmar")
            return {"ok": True}

        with patch.object(mcp_servidor, "_acordar_app", side_effect=acordar):
            resultado = mcp_servidor._alterar_slots(alteracoes)
        return resultado, vistos

    def test_pedido_ainda_valido_e_confirmado_com_hash(self):
        from servidor import servico

        antes = servico.hash_slots(servico.ler_slots())
        resultado, vistos = self._pedir([{"slot": 1, "nome": "Novo nome", "motivo": "teste"}])
        self.assertTrue(resultado["ok"], resultado)
        self.assertEqual(resultado["estado"], "confirmado")
        dados = vistos["dados"]
        self.assertRegex(dados["slots_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(dados["slots_sha256"], antes)
        self.assertEqual(servico.ler_slots()[0]["nome"], "Novo nome")

    def test_alteracao_durante_pedido_e_rejeitada_sem_perder_dados(self):
        from servidor import servico

        original = servico.ler_slots()

        def alterar_slot2():
            atuais = servico.ler_slots()
            atuais[1]["nome"] = "Alterado durante"
            servico.guardar_slots(atuais)

        resultado, vistos = self._pedir(
            [{"slot": 1, "nome": "Nome do pedido", "motivo": "teste"}], alterar_slot2,
        )
        self.assertFalse(resultado["ok"], resultado)
        self.assertEqual(resultado["estado"], "erro")
        self.assertEqual(resultado["codigo"], "confirmacao-desatualizada")
        self.assertEqual(vistos["decisao"]["estado"], "erro")
        finais = servico.ler_slots()
        self.assertEqual(finais[0]["nome"], original[0]["nome"])
        self.assertEqual(finais[1]["nome"], "Alterado durante")


class A7RestauroLigacoes(unittest.TestCase):
    """A7: falhas de restauro não podem ser confirmadas como sucesso."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p3mf-a7-")
        self.addCleanup(self.tmp.cleanup)
        self.d = Path(self.tmp.name).resolve()
        self.home = self.d / "home"; self.home.mkdir()
        self.dsh = self.d / "dsh"; self.dsh.mkdir()
        self.mcp = self.d / "Preparar3MF-MCP.exe"; self.mcp.write_bytes(b"stub")
        self.env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": str(self.d / "dados"),
            "PREPARAR3MF_HOME": str(self.home),
            "DSH_HOME": str(self.dsh),
            "PREPARAR3MF_MCP_EXE": str(self.mcp),
        })
        self.env.start()
        self.addCleanup(self.env.stop)
        from servidor import ligacoes
        self.lig = ligacoes
        self.alvo = self.home / ".claude.json"
        self.alvo.write_text(json.dumps({
            "mcpServers": {"outro": {"command": "x", "args": []}}, "tema": "escuro",
        }), encoding="utf-8")
        self.original = self.alvo.read_bytes()
        self.p_instalado = patch.object(ligacoes, "_claude_instalado", return_value=True)
        self.p_teste = patch.object(ligacoes, "_teste_claude", return_value={"ok": False, "mensagem": "teste falhou"})
        self.p_instalado.start(); self.p_teste.start()
        self.addCleanup(self.p_instalado.stop)
        self.addCleanup(self.p_teste.stop)

    def test_falha_de_restauro_devolve_erro_composto_com_backup(self):
        with patch.object(self.lig, "_restaurar_backup", side_effect=OSError("disco cheio")):
            with self.assertRaises(ErroPreparacao) as ctx:
                self.lig.executar("claude", "ligar", True)
        erro = ctx.exception
        self.assertEqual(erro.codigo, "teste-ligacao-falhou")
        self.assertIn("restauro", erro.mensagem.lower())
        self.assertIn("NÃO foi confirmado", erro.mensagem)
        self.assertTrue(erro.detalhes.get("backup"))
        self.assertTrue(Path(erro.detalhes["backup"]).is_dir())
        # Como o restauro falhou, o ficheiro não pode ter voltado ao original.
        self.assertIn("preparar3mf", self.alvo.read_text(encoding="utf-8"))

    def test_restauro_bem_sucedido_e_verificado(self):
        with self.assertRaises(ErroPreparacao) as ctx:
            self.lig.executar("claude", "ligar", True)
        self.assertEqual(ctx.exception.detalhes.get("restauro"), "verificado")
        self.assertEqual(self.alvo.read_bytes(), self.original)

    def test_dsh_install_com_rc_naozero_falha_restauro(self):
        alvo = self.dsh / "package.json"
        alvo.write_text('{"original": true}\n', encoding="utf-8")
        backup = self.lig._novo_backup("dsh", [("package.json", alvo)])
        alvo.write_text('{"alterado": true}\n', encoding="utf-8")
        with patch.object(self.lig, "_achar_dsh", return_value=Path("dsh-falso")), \
                patch.object(self.lig, "_dsh_exec", return_value={"rc": 7, "stdout": "", "stderr": "falhou"}):
            with self.assertRaises(ErroPreparacao) as ctx:
                self.lig._restaurar_backup(backup)
        self.assertEqual(ctx.exception.codigo, "restauro-falhou")
        self.assertIn("código 7", ctx.exception.mensagem)
        self.assertIn(str(backup["pasta"]), ctx.exception.mensagem)
        self.assertEqual(alvo.read_text(encoding="utf-8"), '{"original": true}\n')

    def test_copia_de_backup_parcial_e_recusada_sem_alterar_alvo(self):
        backup = self.lig._novo_backup("claude", [("claude.json", self.alvo)])
        copia = Path(backup["pasta"]) / backup["meta"]["ficheiros"][0]["copia"]
        copia.write_bytes(self.original[:5])
        self.alvo.write_text('{"sentinela": true}\n', encoding="utf-8")
        with self.assertRaises(ErroPreparacao) as ctx:
            self.lig._restaurar_backup(backup)
        self.assertEqual(ctx.exception.codigo, "restauro-falhou")
        self.assertIn("corrompida", ctx.exception.mensagem)
        self.assertEqual(self.alvo.read_text(encoding="utf-8"), '{"sentinela": true}\n')


class A8A9TestesNode(unittest.TestCase):
    """A8/A9: validação numérica pura em Node (o DOM real é coberto pelo smoke E2E)."""

    @unittest.skipUnless(shutil.which("node"), "node não está instalado")
    def test_parsers_e_limites_da_divisao(self):
        script = RAIZ / "testes" / "divisao_numeros.test.cjs"
        r = subprocess.run(["node", str(script)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stdout + "\n" + r.stderr)
        self.assertIn("divisao_numeros: OK", r.stdout)


class A12GuardasDeGravacaoUI(unittest.TestCase):
    """A12: as secções que gravam inertam campos e não confirmam edições concorrentes."""

    def test_seis_gravacoes_protegem_campos_e_comparam_retrato(self):
        app = (RAIZ / "recursos" / "web" / "app.js").read_text(encoding="utf-8")
        casos = {
            "guardarRegrasAvancado": ("bloquearEdicao(area, true)", "area.value !== texto"),
            "guardarSlotsAvancado": ("bloquearEdicao(painel, true)", "retratoDraft"),
            "salvarSlotsWizard": ("bloquearEdicao(telaWizard, true)", "retratoSlots"),
            "salvarCalibracaoPainel": ("bloquearEdicao(form, true)", "retratoCalib"),
            "guardarIAAvancado": ("bloquearEdicao(painelIA, true)", "retratoIA"),
            "salvarMaquinaAvancado": ("bloquearEdicao(painelMaq, true)", "retratoMaq"),
        }
        for funcao, (bloqueio, retrato) in casos.items():
            with self.subTest(funcao=funcao):
                inicio = app.index(f"async function {funcao}(")
                fim = app.index("\n}", inicio) + 2
                bloco = app[inicio:fim]
                self.assertIn(bloqueio, bloco)
                self.assertIn("bloquearEdicao(", bloco)
                self.assertIn(retrato, bloco)
                self.assertIn("return;", bloco)


if __name__ == "__main__":
    unittest.main()
