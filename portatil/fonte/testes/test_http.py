"""Teste ponta a ponta do servidor local: token, upload, plano, OK, validar, abrir (simulado)."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from unittest.mock import patch

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from ambiente import preparar_ambiente  # noqa: E402

_dados = preparar_ambiente("p3mf-http-")

from servidor.http import ServidorLocal  # noqa: E402

_NS3MF = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"


def _3mf_com_peca_com_furo() -> bytes:
    """3MF de duas peças: uma limpa e outra com uma face em falta (furo)."""
    cubo = ("<vertex x=\"0\" y=\"0\" z=\"0\"/><vertex x=\"10\" y=\"0\" z=\"0\"/>"
            "<vertex x=\"10\" y=\"10\" z=\"0\"/><vertex x=\"0\" y=\"10\" z=\"0\"/>"
            "<vertex x=\"0\" y=\"0\" z=\"10\"/><vertex x=\"10\" y=\"0\" z=\"10\"/>"
            "<vertex x=\"10\" y=\"10\" z=\"10\"/><vertex x=\"0\" y=\"10\" z=\"10\"/>")
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4),
             (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6), (3, 0, 4), (3, 4, 7)]

    def obj(oid: int, tris) -> str:
        t = "".join(f'<triangle v1="{a}" v2="{b}" v3="{c}"/>' for a, b, c in tris)
        return (f'<object id="{oid}" type="model" name="peca-{oid}"><mesh>'
                f'<vertices>{cubo}</vertices><triangles>{t}</triangles></mesh></object>')

    objs = obj(1, faces) + obj(2, faces[:-1])
    doc = (f'<?xml version="1.0" encoding="UTF-8"?><model unit="millimeter" xmlns="{_NS3MF}">'
           f'<resources>{objs}</resources><build>'
           '<item objectid="1" transform="1 0 0 0 1 0 0 0 1 40 40 0" printable="1"/>'
           '<item objectid="2" transform="1 0 0 0 1 0 0 0 1 80 40 0" printable="1"/>'
           '</build></model>')
    ms = ('<?xml version="1.0" encoding="UTF-8"?><config>'
          '<object id="1"><metadata key="extruder" value="1"/></object>'
          '<object id="2"><metadata key="extruder" value="2"/></object>'
          '<plate><metadata key="plater_id" value="1"/></plate></config>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, conteudo in (
            ("3D/3dmodel.model", doc),
            ("Metadata/model_settings.config", ms),
            ("[Content_Types].xml",
             '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'),
        ):
            info = zipfile.ZipInfo(nome, date_time=(2026, 12, 26, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, conteudo.encode("utf-8"))
    return buf.getvalue()


class HTTPServidor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="p3mf-http-dados-")
        cls.env = patch.dict(os.environ, {
            "PREPARAR3MF_DADOS": cls.tmp.name, "PREPARAR3MF_DADOS_ANTIGOS": str(RAIZ / "dados-base"),
            "PREPARAR3MF_HOME": str(Path(cls.tmp.name) / "home"),
            "DSH_HOME": str(Path(cls.tmp.name) / "dsh"),
        })
        cls.env.start()
        cls.srv = ServidorLocal(port=0, abrir_browser=False)
        cls.srv.iniciar(abrir=False)
        cls.conn = http.client.HTTPConnection("127.0.0.1", cls.srv.porta, timeout=240)
        cls.cookie = ""
        cls._autenticar()
        cls.post = {"Cookie": cls.cookie, "X-Preparar3mf": "1"}

    @classmethod
    def _autenticar(cls):
        c = http.client.HTTPConnection("127.0.0.1", cls.srv.porta, timeout=30)
        c.request("GET", "/?token=" + urllib.parse.quote(cls.srv.token))
        r = c.getresponse(); r.read()
        assert r.status == 303, r.status
        cls.cookie = r.getheader("Set-Cookie").split(";")[0]
        c.close()

    @classmethod
    def tearDownClass(cls):
        try:
            cls.srv.httpd.shutdown(); cls.srv.httpd.server_close(); cls.conn.close()
        finally:
            cls.env.stop(); cls.tmp.cleanup()

    def req(self, metodo, rota, headers=None, corpo=None, timeout=240):
        h = dict(headers or {})
        if isinstance(corpo, (dict, list)):
            corpo = json.dumps(corpo).encode("utf-8"); h.setdefault("Content-Type", "application/json")
        self.conn.timeout = timeout
        self.conn.request(metodo, rota, body=corpo, headers=h)
        r = self.conn.getresponse(); dados = r.read()
        return r.status, dict(r.getheaders()), dados

    def json_req(self, metodo, rota, headers=None, corpo=None, timeout=240):
        st, hd, dados = self.req(metodo, rota, headers, corpo, timeout)
        try:
            return st, json.loads(dados)
        except ValueError:
            return st, {"_bruto": dados[:200]}

    def test_1_autenticacao_e_protecoes(self):
        st, _, _ = self.req("GET", "/")
        self.assertEqual(st, 401)
        st, hd, _ = self.req("GET", "/?token=errado")
        self.assertEqual(st, 401)
        st, obj = self.json_req("GET", "/api/saude", {"Cookie": self.cookie})
        self.assertEqual(st, 200); self.assertTrue(obj["ok"]); self.assertTrue(obj["nunca_imprime"])
        self.assertNotIn(self.srv.token, json.dumps(obj))
        st, _ = self.json_req("POST", "/api/slots", {"Cookie": self.cookie}, {"slots": []})
        self.assertEqual(st, 403)
        # IA: a chave fica no cofre, nunca é devolvida nem guardada no JSON de configuração.
        segredo = "sk-http-nao-real-123456789"
        st, obj = self.json_req("POST", "/api/ia/config", self.post, {
            "provider": "openai", "model": "modelo-teste", "base_url": "https://exemplo.invalid/v1", "api_key": segredo})
        self.assertEqual(st, 200, obj); self.assertTrue(obj["config"]["chave_guardada"])
        self.assertEqual(obj["config"]["base_url"], "https://api.openai.com/v1")
        self.assertNotIn(segredo, json.dumps(obj))
        st, obj = self.json_req("GET", "/api/ia/config", {"Cookie": self.cookie})
        self.assertEqual(st, 200); self.assertNotIn(segredo, json.dumps(obj))
        d = Path(self.tmp.name)
        self.assertNotIn(segredo, (d / "ia_config.json").read_text(encoding="utf-8"))
        for p in d.rglob("*"):
            if p.is_file() and p.name != "ia_config.json":
                try:
                    self.assertNotIn(segredo.encode(), p.read_bytes(), str(p))
                except OSError:
                    pass
        # A chave fica limpa para os testes seguintes não tentarem rede real.
        st, obj = self.json_req("POST", "/api/ia/config", self.post, {"apagar_chave": True})
        self.assertEqual(st, 200, obj)
        self.assertFalse(obj["config"]["chave_guardada"])

    def test_1a_recursos_de_idioma(self):
        st, hd, dados = self.req("GET", "/idiomas.js", {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        self.assertIn("javascript", hd.get("Content-Type", "").lower())
        self.assertIn(b"Preparar3MFIdioma", dados)
        st, _, dados = self.req("GET", "/", {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        self.assertIn(b'id="seletor-idioma"', dados)
        self.assertIn(b'src="/idiomas.js"', dados)

    def test_1b_perfil_oficial_e_referencia_por_http(self):
        qs = urllib.parse.urlencode({
            "material": "PLA", "bico_mm": "0.4", "impressora": "Anycubic Kobra S1 Max",
        })
        st, obj = self.json_req("GET", f"/api/calibracoes/perfil-oficial?{qs}", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["ok"])
        perfil = obj["perfil"]
        self.assertEqual(perfil["nome_perfil"], "Anycubic PLA @Anycubic Kobra S1 Max 0.4 nozzle")
        self.assertEqual(set(perfil["valores"]), {
            "temperatura_c", "temperatura_primeira_camada_c", "flow_ratio",
            "fluxo_maximo_mm3_s", "pressure_advance",
        })
        st, obj = self.json_req("GET", "/api/calibracoes/perfil-oficial?material=XYZ&bico_mm=0.4",
                                {"Cookie": self.cookie})
        self.assertGreaterEqual(st, 400, obj)
        self.assertIn("erro", obj)
        payload = {
            "slot": 1, "nome": "Ref HTTP PLA 0.4", "material": "PLA", "bico_mm": "0.4",
            **perfil["valores"],
            "fonte": "Perfil oficial: Anycubic PLA @Anycubic Kobra S1 Max 0.4 nozzle — referência, não medição",
            "data": "2026-12-28", "aceite": True, "bobina_marca": "Anycubic", "bobina_cor": "#000000",
            "origem": "referencia_oficial",
            "perfil_oficial": {
                "nome": perfil["nome_perfil"], "slicer": perfil["slicer"], "marca": perfil["marca"],
                "material": perfil["material"], "bico_mm": perfil["bico_mm"],
                "impressora": perfil["impressora"], "fonte_perfis": perfil["fonte_perfis"],
            },
        }
        st, obj = self.json_req("POST", "/api/calibracoes", self.post, payload)
        self.assertEqual(st, 200, obj)
        salva = obj["calibracao"]
        self.assertEqual(salva["origem"], "referencia_oficial")
        self.assertEqual(salva["perfil_oficial"]["nome"], perfil["nome_perfil"])
        st, obj = self.json_req("GET", "/api/calibracoes", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        encontrada = [c for c in obj["calibracoes"] if c["id"] == salva["id"]]
        self.assertEqual(len(encontrada), 1)
        self.assertEqual(encontrada[0]["origem"], "referencia_oficial")
        st, obj = self.json_req("POST", "/api/calibracoes/remover", self.post, {"id": salva["id"]})
        self.assertEqual(st, 200, obj)

    def test_2_fluxo_completo_3mf(self):
        # Slots e upload de um 3MF real já adaptado à S1 Max (pintura/suportes).
        st, obj = self.json_req("POST", "/api/slots", self.post, {"slots": [
            {"nome": "vermelho", "marca": "Anycubic", "cor": "#c83232", "material": "PLA"},
            {"nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": "PETG"}, {}, {}]})
        self.assertEqual(st, 200, obj)
        arq = (RAIZ / "testes" / "fixtures" / "pintura-costuras-suportes.3mf").read_bytes()
        st, _, dados = self.req("POST", "/api/carregar?nome=peca.3mf", {**self.post, "Content-Type": "application/octet-stream"}, arq)
        obj = json.loads(dados); self.assertEqual(st, 200, obj)
        tid = obj["trabalho"]["trabalho_id"]
        self.assertEqual(obj["trabalho"]["tamanho_bytes"], len(arq))
        st, obj = self.json_req("POST", "/api/analisar", self.post, {"trabalho_id": tid, "bico_mm": "0.4", "objetivo": "equilibrado"})
        self.assertEqual(st, 200, obj)
        a = obj["analise"]
        self.assertTrue(a["valido"]); self.assertGreaterEqual(a["pintura"]["por_tipo"].get("paint_seam", 0), 2)
        st, obj = self.json_req("POST", "/api/propor", self.post, {"trabalho_id": tid, "bico_mm": "0.4", "objetivo": "equilibrado", "usar_ia": False})
        self.assertEqual(st, 200, obj)
        plano = obj["plano"]; pid = plano["plano_id"]; sha = plano["sha256_plano"]
        self.assertTrue(plano["pode_aplicar"], plano.get("bloqueios"))
        self.assertTrue(plano["comparacao"]["disponivel"], plano["comparacao"].get("motivo"))
        self.assertNotIn("_interno", plano)
        # Aplicar sem OK ou com hash errado é recusado pelo código.
        st, obj = self.json_req("POST", "/api/aplicar", self.post, {"plano_id": pid, "confirmado": True, "sha256_plano": "0" * 64})
        self.assertEqual(st, 409, obj); self.assertEqual(obj["erro"]["codigo"], "confirmacao-desatualizada")
        st, obj = self.json_req("POST", "/api/aplicar", self.post, {"plano_id": pid, "confirmado": False, "sha256_plano": sha})
        self.assertEqual(st, 409, obj); self.assertEqual(obj["erro"]["codigo"], "confirmacao-em-falta")
        st, obj = self.json_req("POST", "/api/aplicar", self.post, {"plano_id": pid, "confirmado": True, "sha256_plano": sha})
        self.assertEqual(st, 200, obj)
        res = obj["resultado"]; plano = obj["plano"]
        self.assertTrue(Path(res["arquivo_saida"]).is_file())
        self.assertNotEqual(Path(res["arquivo_saida"]).resolve(), (RAIZ / "testes" / "fixtures" / "pintura-costuras-suportes.3mf").resolve())
        saida_sha = hashlib.sha256(Path(res["arquivo_saida"]).read_bytes()).hexdigest()
        self.assertEqual(saida_sha, plano["saida_3mf_sha256"])
        # Abrir antes de validar é recusado.
        st, obj = self.json_req("POST", "/api/abrir", self.post, {"plano_id": pid})
        self.assertEqual(st, 409, obj)
        st, obj = self.json_req("POST", "/api/validar", self.post, {"plano_id": pid})
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["validacao"]["valido"], obj["validacao"]["estrutural"]["erros"] + [obj["validacao"]["fatiamento"].get("mensagem", "")])
        self.assertEqual(obj["plano"]["validacao"]["arquivo_saida_sha256"], saida_sha)
        # Descarregar o mesmo ficheiro.
        st, hd, dados = self.req("GET", f"/api/saida/{pid}", {"Cookie": self.cookie})
        self.assertEqual(st, 200); self.assertEqual(hashlib.sha256(dados).hexdigest(), saida_sha)
        # Abrir depois de validar: substituir só o lançamento da janela para não abrir GUI no teste.
        with patch("ponte_slicer.cli.abrir_no_slicer", return_value={"mensagem": "janela simulada no teste", "nunca_impresso": True}) as abrir:
            st, obj = self.json_req("POST", "/api/abrir", self.post, {"plano_id": pid})
            self.assertEqual(st, 200, obj)
            abrir.assert_called_once()
        self.assertTrue(obj["abertura"]["nunca_impresso"])
        self.assertTrue(obj["abertura"]["nao_fatiado_ao_abrir"])
        # O ficheiro de trabalho é uma cópia; o fixture original não foi alterado.
        self.assertEqual(hashlib.sha256((RAIZ / "testes" / "fixtures" / "pintura-costuras-suportes.3mf").read_bytes()).hexdigest(),
                         hashlib.sha256(arq).hexdigest())

    def test_3_upload_invalido_e_rotas_protegidas(self):
        st, obj = self.json_req("POST", "/api/carregar?nome=../mau.exe", {**self.post, "Content-Type": "application/octet-stream"}, b"abc")
        self.assertEqual(st, 400, obj)
        st, obj = self.json_req("POST", "/api/propor", self.post, {"trabalho_id": "inexistente", "bico_mm": "0.4", "objetivo": "equilibrado"})
        self.assertEqual(st, 400, obj)
        st, obj = self.json_req("GET", "/api/planos", {"Cookie": self.cookie})
        self.assertEqual(st, 200); self.assertGreaterEqual(len(obj["planos"]), 1)

    def test_2b_erro_de_reparacao_por_http_traz_contexto_de_retoma(self):
        """A resposta de erro identifica as peças para a UI oferecer continuar sem reparar."""
        from motor import malhas_avancado as ma
        st, obj = self.json_req("POST", "/api/slots", self.post, {"slots": [
            {"nome": "vermelho", "marca": "Anycubic", "cor": "#c83232", "material": "PLA"},
            {"nome": "azul", "marca": "Anycubic", "cor": "#2855d8", "material": "PLA"}, {}, {}]})
        self.assertEqual(st, 200, obj)
        arq = _3mf_com_peca_com_furo()
        st, _, dados = self.req("POST", "/api/carregar?nome=reparacao.3mf",
                                {**self.post, "Content-Type": "application/octet-stream"}, arq)
        obj = json.loads(dados); self.assertEqual(st, 200, obj)
        tid = obj["trabalho"]["trabalho_id"]
        st, obj = self.json_req("POST", "/api/propor", self.post, {
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "equilibrado", "usar_ia": False})
        self.assertEqual(st, 200, obj)
        plano = obj["plano"]; pid = plano["plano_id"]; sha = plano["sha256_plano"]
        rp = (plano.get("malhas_avancado") or {}).get("reparacao_pecas") or {}
        alvos = rp.get("elegiveis_com_defeito") or []
        self.assertTrue(alvos, "a peça com furo devia ser elegível")
        alvo = alvos[0]

        def _falha(malha):
            return None, {"motivo": "A reparação não conseguiu deixar a malha válida; nada foi alterado. "
                                    "2 aresta(s) abertas: a malha não é estanque. "
                                    "1 aresta(s) partilhada(s) por mais de dois triângulos (não manifold)."}

        with patch.object(ma, "reparar_malha", side_effect=_falha):
            st, obj = self.json_req("POST", "/api/aplicar", self.post, {
                "plano_id": pid, "confirmado": True, "sha256_plano": sha,
                "operacoes": {"reparar_pecas": [alvo]}})
        self.assertEqual(st, 400, obj)
        self.assertFalse(obj["ok"])
        erro = obj["erro"]
        self.assertEqual(erro["codigo"], "reparacao-falhou")
        det = erro["detalhes"]
        self.assertTrue(det["reparacao_local_falhou"])
        self.assertTrue(det["continuar_sem_reparar"])
        self.assertEqual([p["id"] for p in det["pecas"]], [alvo])
        # o plano não ficou aplicado; o original está intacto
        st, obj = self.json_req("GET", "/api/planos", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        achado = next((p for p in obj["planos"] if p.get("plano_id") == pid), None)
        if achado is not None:
            self.assertNotIn("aplicado_em", achado)
        self.assertEqual(arq, _3mf_com_peca_com_furo())

    def test_4_validar_plano_inexistente_da_404_ou_erro_claro(self):
        st, obj = self.json_req("GET", "/api/planos/00000000-0000-0000-0000-000000000000", {"Cookie": self.cookie})
        self.assertEqual(st, 400, obj)

    def test_5_assistente_escritas_ia_sem_chave_e_ligacoes_isoladas(self):
        st, obj = self.json_req("GET", "/api/assistente", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["primeira_abertura"])
        self.assertEqual(obj["deteccao"]["impressora"], "Anycubic Kobra S1 Max Combo + ACE 2 Pro")
        st, obj = self.json_req("POST", "/api/assistente", self.post, {"bico_mm": "0.6", "concluido": True})
        self.assertEqual(st, 200, obj)
        self.assertTrue(obj["assistente"]["concluido"])
        self.assertEqual(obj["assistente"]["bico_mm"], "0.6")
        st, obj = self.json_req("POST", "/api/assistente", self.post, {"bico_mm": "0.8"})
        self.assertEqual(st, 400, obj)
        st, obj = self.json_req("GET", "/api/escritas", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertGreaterEqual(len(obj["manifesto"]["fora"]), 5)
        nota = obj["manifesto"]["nota"]
        self.assertIn("nunca escreve", nota)
        self.assertIn("versões antigas", nota)
        self.assertIn("OrcaSlicer", nota)
        st, obj = self.json_req("POST", "/api/ia/testar", self.post, {"provider": "openai", "model": "x"})
        self.assertEqual(st, 200, obj)
        self.assertFalse(obj["resultado"]["ok"])
        self.assertEqual(obj["resultado"]["codigo"], "ia-sem-chave")
        st, obj = self.json_req("GET", "/api/ligacoes", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertEqual([x["id"] for x in obj["ligacoes"]], ["dsh", "claude", "antigravity"])
        self.assertFalse(any(x["ligado"] for x in obj["ligacoes"]))
        self.assertTrue(any("não está instalado" in a for x in obj["ligacoes"] for a in x["avisos"]))
        # Abrir pasta é simulado para não abrir o Explorer durante os testes.
        with patch("servidor.escritas.abrir_no_explorador", return_value={"ok": True, "caminho": "simulado", "aberta": True}) as abrir:
            st, obj = self.json_req("POST", "/api/abrir-pasta", self.post, {"tipo": "dados"})
            self.assertEqual(st, 200, obj)
            abrir.assert_called_once()

    def test_6_pendente_mcp_confirmado_pela_rota(self):
        st, obj = self.json_req("GET", "/api/slots", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        atuais = obj["slots"]
        propostos = [dict(s) for s in atuais]; propostos[3]["nome"] = "amarelo-teste"
        from servidor import pendentes, servico
        pedido = pendentes.novo("alterar_slots", {"slots": propostos,
            "slots_sha256": servico.hash_slots(atuais), "alteracoes": [
            {"slot": 4, "campo": "nome", "de": atuais[3]["nome"], "para": "amarelo-teste", "motivo": "teste"},
        ], "avisos": []})
        st, obj = self.json_req("GET", "/api/pendentes", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertIn(pedido["id"], [p["id"] for p in obj["pendentes"]])
        st, obj = self.json_req("POST", "/api/pendentes/" + pedido["id"], self.post, {"decisao": "confirmar"})
        self.assertEqual(st, 200, obj)
        self.assertEqual(obj["pedido"]["estado"], "confirmado")
        st, obj = self.json_req("GET", "/api/slots", {"Cookie": self.cookie})
        self.assertEqual(obj["slots"][3]["nome"], "amarelo-teste")

    def test_7_preview_e_relatorio_divisao_por_http(self):
        st, obj = self.json_req("POST", "/api/slots", self.post, {"slots": [
            {"nome": "preto", "marca": "Anycubic", "cor": "#000000", "material": "PLA"}, {}, {}, {}]})
        self.assertEqual(st, 200, obj)
        arq = (RAIZ / "amostras" / "cubo.stl").read_bytes()
        st, _, dados = self.req("POST", "/api/carregar?nome=cubo.stl",
                                {**self.post, "Content-Type": "application/octet-stream"}, arq)
        obj = json.loads(dados)
        self.assertEqual(st, 200, obj)
        tid = obj["trabalho"]["trabalho_id"]
        st, obj = self.json_req("POST", "/api/divisao/planear", self.post, {
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "funcional",
            "impressora": "Anycubic Kobra S1 Max", "eixo": "x", "posicao_mm": 10,
            "conectores": {"ativo": False}, "suporte_variante": "sem_suportes"})
        self.assertEqual(st, 200, obj)
        plano = obj["divisao"]
        did = plano["divisao_id"]
        # sem cookie/sessão → 401 em todas as rotas novas
        for rota in ("preview", "relatorio.html", "relatorio.pdf"):
            st, _, _ = self.req("GET", f"/api/divisao/{did}/{rota}")
            self.assertEqual(st, 401, rota)
        st, obj = self.json_req("GET", f"/api/divisao/{did}/preview", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertIn("<svg", obj["svg"])
        self.assertEqual(len(obj["partes"]), 2)
        st, hd, dados = self.req("GET", f"/api/divisao/{did}/relatorio.html", {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        self.assertIn("text/html", hd.get("Content-Type", ""))
        html = dados.decode("utf-8")
        self.assertIn(plano["sha256_original"], html)
        self.assertIn("Checklist", html)
        st, hd, dados = self.req("GET", f"/api/divisao/{did}/relatorio.pdf", {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        self.assertIn("application/pdf", hd.get("Content-Type", ""))
        self.assertTrue(dados.startswith(b"%PDF-1.4"))
        self.assertTrue(dados.rstrip().endswith(b"%%EOF"))
        # relatório de um plano de preparação normal (propor sem IA)
        st, obj = self.json_req("POST", "/api/propor", self.post, {
            "trabalho_id": tid, "bico_mm": "0.4", "objetivo": "equilibrado", "usar_ia": False})
        self.assertEqual(st, 200, obj)
        plano_n = obj["plano"]
        pid_n = plano_n["plano_id"]
        st, hd, dados = self.req("GET", f"/api/planos/{pid_n}/relatorio.html", {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        html = dados.decode("utf-8")
        self.assertIn(plano_n["sha256_original"], html)
        self.assertIn("Checklist", html)
        st, hd, dados = self.req("GET", f"/api/planos/{pid_n}/relatorio.pdf", {"Cookie": self.cookie})
        self.assertEqual(st, 200)
        self.assertIn("application/pdf", hd.get("Content-Type", ""))
        self.assertTrue(dados.startswith(b"%PDF-1.4"))
        self.assertTrue(dados.rstrip().endswith(b"%%EOF"))
        st, _, _ = self.req("GET", f"/api/planos/{pid_n}/relatorio.html")
        self.assertEqual(st, 401)
        # rotas da Fase 5/6: presets, trabalhos, comparação, lote, IA e migração
        st, obj = self.json_req("GET", "/api/presets", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        st, obj = self.json_req("POST", "/api/presets", self.post, {
            "nome": "S1 Max 0.4 equilibrado", "opcoes": {"bico_mm": "0.4", "objetivo": "equilibrado"}})
        self.assertEqual(st, 200, obj)
        id_preset = obj["preset"]["id"]
        st, obj = self.json_req("GET", "/api/presets", {"Cookie": self.cookie})
        self.assertIn(id_preset, [p["id"] for p in obj["presets"]])
        st, obj = self.json_req("GET", "/api/trabalhos", {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertIn(tid, [t["trabalho_id"] for t in obj["trabalhos"]])
        st, obj = self.json_req("GET", f"/api/planos/comparar?a={pid_n}&b={pid_n}",
                                {"Cookie": self.cookie})
        self.assertEqual(st, 200, obj)
        self.assertTrue(all(obj["comparacao"]["iguais"].values()))
        self.assertEqual(obj["comparacao"]["config_diferencas_total"], 0)
        st, obj = self.json_req("POST", "/api/lote/propor", self.post, {
            "trabalho_ids": [tid], "bico_mm": "0.4", "objetivo": "equilibrado", "usar_ia": False})
        self.assertEqual(st, 200, obj)
        self.assertEqual(obj["lote"]["total"], 1)
        self.assertTrue(obj["lote"]["nunca_aplicou"])
        st, obj = self.json_req("POST", "/api/ia/rejeitar", self.post, {
            "plano_id": pid_n, "chaves": ["paredes"]})
        self.assertIn(st, (400, 409))
        self.assertFalse(obj["ok"])
        self.assertEqual(obj["erro"]["codigo"], "ia-sem-sugestoes")
        st, obj = self.json_req("POST", "/api/migracao/backup", self.post, {"motivo": "teste"})
        self.assertEqual(st, 200, obj)
        st, obj = self.json_req("POST", "/api/migracao/rollback", self.post, {"confirmado": False})
        self.assertIn(st, (400, 409))
        self.assertEqual(obj["erro"]["codigo"], "confirmacao-em-falta")
        st, obj = self.json_req("POST", "/api/presets/remover", self.post, {"id": id_preset})
        self.assertEqual(st, 200, obj)
        self.assertEqual((RAIZ / "amostras" / "cubo.stl").read_bytes(), arq)


if __name__ == "__main__":
    unittest.main(verbosity=2)
