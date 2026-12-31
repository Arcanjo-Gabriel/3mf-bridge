"""Preview 3D local (SVG/JSON) e relatório de preparação HTML/PDF imprimível.

Tudo é local e sem dependências externas: a projeção isométrica e a sombra
simples são calculadas em Python puro; o SVG é embutido na UI e no HTML; o PDF
é escrito diretamente (PDF 1.4, Helvetica, WinAnsi, vetores dos polígonos).
Nada aqui imprime, envia, altera ficheiros ou perfis dos slicers.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from html import escape as _esc_html
from xml.sax.saxutils import escape as _esc_xml

from .erros import ErroPreparacao

_CORES = [
    (78, 121, 167), (242, 142, 43), (89, 161, 79), (225, 87, 89),
    (155, 126, 184), (255, 157, 167), (118, 183, 178), (156, 117, 95),
    (204, 187, 68), (140, 86, 75), (127, 127, 127), (44, 160, 44),
]
_YAW = math.radians(35.0)
_PITCH = math.radians(25.0)
_LUZ = (-0.35, 0.55, 0.76)


def _norm3(v):
    c = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if c < 1e-12:
        return (0.0, 0.0, 1.0)
    return (v[0] / c, v[1] / c, v[2] / c)


def _proj(p):
    x, y, z = p
    cy, sy = math.cos(_YAW), math.sin(_YAW)
    cp, sp = math.cos(_PITCH), math.sin(_PITCH)
    xr = x * cy - y * sy
    yr = x * sy + y * cy
    y2 = yr * cp - z * sp
    z2 = yr * sp + z * cp
    return (xr, -y2, z2)


def _proj_vetor(v):
    x, y, z = v
    cy, sy = math.cos(_YAW), math.sin(_YAW)
    cp, sp = math.cos(_PITCH), math.sin(_PITCH)
    xr = x * cy - y * sy
    yr = x * sy + y * cy
    return (xr, yr * cp - z * sp, yr * sp + z * cp)


def preview_dados(resultado: dict, malhas, largura: int = 760, altura: int = 520,
                  max_por_parte: int = 9000) -> dict:
    """Dados de preview (polígonos já projetados e ordenados por profundidade)."""
    partes = resultado.get("partes") or []
    poligonos = []
    todos = []
    for i, malha in enumerate(malhas, 1):
        info = partes[i - 1] if i - 1 < len(partes) else {}
        cor = _CORES[(i - 1) % len(_CORES)]
        tris = list(malha.triangulos)
        if len(tris) > max_por_parte:
            def area2(t):
                a, b, c = malha.vertices[t[0]], malha.vertices[t[1]], malha.vertices[t[2]]
                ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
                vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
                nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
                return nx * nx + ny * ny + nz * nz
            tris = sorted(tris, key=area2, reverse=True)[:max_por_parte]
        for a, b, c in tris:
            p0, p1, p2 = malha.vertices[a], malha.vertices[b], malha.vertices[c]
            q0, q1, q2 = _proj(p0), _proj(p1), _proj(p2)
            n = _norm3((
                (p1[1] - p0[1]) * (p2[2] - p0[2]) - (p1[2] - p0[2]) * (p2[1] - p0[1]),
                (p1[2] - p0[2]) * (p2[0] - p0[0]) - (p1[0] - p0[0]) * (p2[2] - p0[2]),
                (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0]),
            ))
            nv = _proj_vetor(n)
            brilho = 0.38 + 0.62 * abs(nv[0] * _LUZ[0] + nv[1] * _LUZ[1] + nv[2] * _LUZ[2])
            rgba = tuple(max(0, min(255, int(ch * brilho))) for ch in cor)
            item = {
                "parte": i, "pts2": [(q0[0], q0[1]), (q1[0], q1[1]), (q2[0], q2[1])],
                "prof": (q0[2] + q1[2] + q2[2]) / 3.0, "cor": rgba,
            }
            poligonos.append(item)
            todos.extend(item["pts2"])
    marcadores = []
    for corte in resultado.get("cortes") or []:
        con = corte.get("conectores") or {}
        if not con.get("aplicados"):
            continue
        for j, col in enumerate(con.get("colocados") or [], 1):
            centro = col.get("centro_face_mm")
            if not centro:
                continue
            q = _proj(tuple(centro))
            marcadores.append({"x": q[0], "y": q[1], "prof": q[2],
                               "rotulo": f"C{corte.get('indice', '')}.{j}"})
    if todos:
        xs = [p[0] for p in todos] + [m["x"] for m in marcadores]
        ys = [p[1] for p in todos] + [m["y"] for m in marcadores]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    else:
        x0 = y0 = 0.0
        x1 = y1 = 1.0
    pad = 28.0
    esc = min((largura - 2 * pad) / max(x1 - x0, 1e-6), (altura - 2 * pad) / max(y1 - y0, 1e-6))
    ox = pad + ((largura - 2 * pad) - (x1 - x0) * esc) / 2.0 - x0 * esc
    oy = pad + ((altura - 2 * pad) - (y1 - y0) * esc) / 2.0 - y0 * esc
    for pg in poligonos:
        pg["pts"] = [(ox + x * esc, oy + y * esc) for x, y in pg.pop("pts2")]
    for m in marcadores:
        m["x"] = ox + m["x"] * esc
        m["y"] = oy + m["y"] * esc
    poligonos.sort(key=lambda p: p["prof"], reverse=True)
    marcadores.sort(key=lambda m: m["prof"], reverse=True)
    return {
        "largura": largura, "altura": altura, "poligonos": poligonos, "marcadores": marcadores,
        "partes": [{
            "indice": i, "cor": _CORES[(i - 1) % len(_CORES)],
            "rotulo": f"Parte {i}",
            "dimensoes_mm": (partes[i - 1].get("dimensoes_mm") if i - 1 < len(partes) else None),
            "volume_mm3": (partes[i - 1].get("volume_mm3") if i - 1 < len(partes) else None),
            "papel_conectores": (partes[i - 1].get("papel_conectores") if i - 1 < len(partes) else None),
        } for i in range(1, len(malhas) + 1)],
    }


def svg_de_preview(preview: dict, *, com_legenda: bool = True) -> str:
    w, h = int(preview.get("largura") or 760), int(preview.get("altura") or 520)
    partes = []
    partes.append(f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" '
                  f'viewBox="0 0 {w} {h}" role="img" aria-label="Pré-visualização 3D das partes cortadas">')
    partes.append('<rect width="100%" height="100%" fill="#f7f9fc"/>')
    for pg in preview.get("poligonos") or []:
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in pg["pts"])
        r, g, b = pg["cor"]
        partes.append(f'<polygon points="{pts}" fill="rgb({r},{g},{b})" stroke="rgba(0,0,0,0.10)" stroke-width="0.35"/>')
    for m in preview.get("marcadores") or []:
        partes.append(f'<circle cx="{m["x"]:.1f}" cy="{m["y"]:.1f}" r="6" fill="#ffffff" stroke="#1f2937" stroke-width="1.2"/>')
        partes.append(f'<text x="{m["x"]:.1f}" y="{m["y"] + 3.4:.1f}" text-anchor="middle" '
                      f'font-family="Segoe UI,Arial,sans-serif" font-size="7" font-weight="700" fill="#1f2937">'
                      f'{_esc_xml(str(m["rotulo"]))}</text>')
    if com_legenda:
        y = h - 12
        x = 14
        for p in preview.get("partes") or []:
            r, g, b = p.get("cor") or (120, 120, 120)
            texto = f"{p.get('rotulo')} · {p.get('papel_conectores') or 'sem conectores'}"
            partes.append(f'<rect x="{x}" y="{y - 9}" width="10" height="10" fill="rgb({r},{g},{b})" stroke="#333" stroke-width="0.4"/>')
            partes.append(f'<text x="{x + 14}" y="{y}" font-family="Segoe UI,Arial,sans-serif" font-size="11" fill="#1f2937">'
                          f'{_esc_xml(texto)}</text>')
            x += 14 + 7 * len(texto) + 18
            if x > w - 140:
                break
    partes.append('</svg>')
    return "".join(partes)


def _linhas_pdf(texto: str, largura_pt: float, tamanho: float) -> list[str]:
    """Quebra simples de texto para o PDF (largura aproximada em Helvetica)."""
    max_chars = max(12, int(largura_pt / (tamanho * 0.52)))
    saida = []
    for paragrafo in str(texto or "").split("\n"):
        palavras = paragrafo.split(" ")
        linha = ""
        for palavra in palavras:
            cand = (linha + " " + palavra).strip()
            if len(cand) <= max_chars:
                linha = cand
            else:
                if linha:
                    saida.append(linha)
                while len(palavra) > max_chars:
                    saida.append(palavra[:max_chars])
                    palavra = palavra[max_chars:]
                linha = palavra
        saida.append(linha)
    return saida or [""]


def _pdf_esc(texto: str) -> bytes:
    bruto = str(texto or "").encode("cp1252", errors="replace")
    return bruto.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


class _PaginaPDF:
    def __init__(self, largura=595.28, altura=841.89):
        self.largura = largura
        self.altura = altura
        self.partes: list[bytes] = []
        self.y = altura - 52.0
        self.margem = 46.0
        self.numero = 0
        self.rodape = "Preparar 3MF — relatório de preparação. Nunca imprime nem envia para a impressora."

    def texto(self, texto: str, tamanho: float = 10.0, negrito: bool = False,
              cor=(0.1, 0.1, 0.1), espaco_antes: float = 0.0, x: float | None = None,
              largura: float | None = None):
        fonte = b"/F2" if negrito else b"/F1"
        largura = largura if largura is not None else (self.largura - 2 * self.margem)
        x = x if x is not None else self.margem
        self.y -= espaco_antes
        for linha in _linhas_pdf(texto, largura, tamanho):
            if self.y < 46.0:
                raise _PaginaCheia()
            self.y -= tamanho * 1.32
            self.partes.append(
                b"BT " + fonte + b" " + f"{tamanho:.2f}".encode() + b" Tf "
                + f"{cor[0]:.3f} {cor[1]:.3f} {cor[2]:.3f} rg ".encode()
                + b"1 0 0 1 " + f"{x:.2f} {self.y:.2f}".encode() + b" Tm ("
                + _pdf_esc(linha) + b") Tj ET\n"
            )

    def regra(self):
        self.y -= 6.0
        self.partes.append(f"0.78 0.80 0.84 RG 0.7 w {self.margem:.2f} {self.y:.2f} m "
                           f"{self.largura - self.margem:.2f} {self.y:.2f} l S\n".encode())
        self.y -= 4.0

    def checkbox(self, texto: str):
        if self.y < 56.0:
            raise _PaginaCheia()
        self.y -= 14.0
        self.partes.append(f"0.2 0.2 0.2 RG 0.8 w {self.margem:.2f} {self.y - 1:.2f} 9 9 re S\n".encode())
        self.partes.append(
            b"BT /F1 9.5 Tf 0.1 0.1 0.1 rg 1 0 0 1 " + f"{self.margem + 15:.2f} {self.y + 1.2:.2f}".encode()
            + b" Tm (" + _pdf_esc(texto) + b") Tj ET\n"
        )
        self.y -= 6.0

    def poligonos(self, preview: dict, largura_pt: float = 420.0):
        polis = preview.get("poligonos") or []
        if not polis:
            return
        marc = preview.get("marcadores") or []
        xs = [p[0] for pg in polis for p in pg["pts"]] + [m["x"] for m in marc]
        ys = [p[1] for pg in polis for p in pg["pts"]] + [m["y"] for m in marc]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        alt = max(60.0, largura_pt * (y1 - y0) / max(x1 - x0, 1e-6))
        if alt > 320.0:
            largura_pt = largura_pt * 320.0 / alt
            alt = 320.0
        if self.y - alt < 56.0:
            raise _PaginaCheia()
        topo = self.y - 6.0
        ox = self.margem + (self.largura - 2 * self.margem - largura_pt) / 2.0
        esc = min(largura_pt / max(x1 - x0, 1e-6), alt / max(y1 - y0, 1e-6))
        largura_real = (x1 - x0) * esc
        xbase = ox + (largura_pt - largura_real) / 2.0 - x0 * esc
        ybase = (topo - alt) + (alt - (y1 - y0) * esc) / 2.0 + y1 * esc

        def pt(x, y):
            return xbase + x * esc, ybase - y * esc

        self.partes.append(f"1 1 1 rg {ox:.2f} {topo - alt:.2f} {largura_pt:.2f} {alt:.2f} re f\n".encode())
        for pg in polis:
            r, g, b = pg["cor"]
            ps = [pt(x, y) for x, y in pg["pts"]]
            cmd = f"{r / 255:.3f} {g / 255:.3f} {b / 255:.3f} rg " + " ".join(
                f"{x:.2f} {y:.2f} " + ("m" if i == 0 else "l") for i, (x, y) in enumerate(ps)) + " h f\n"
            self.partes.append(cmd.encode())
        for m in marc:
            mx, my = pt(m["x"], m["y"])
            self.partes.append(f"0.15 0.15 0.15 rg {mx - 1.6:.2f} {my - 1.6:.2f} 3.2 3.2 re f "
                               f"1 1 1 rg {mx - 0.9:.2f} {my - 0.9:.2f} 1.8 1.8 re f\n".encode())
        self.y = topo - alt - 8.0

    def rodape_final(self):
        self.partes.append(
            b"BT /F1 7.5 Tf 0.45 0.47 0.5 rg 1 0 0 1 " + f"{self.margem:.2f} 24".encode()
            + b" Tm (" + _pdf_esc(self.rodape) + b") Tj ET\n"
            + b"BT /F1 7.5 Tf 0.45 0.47 0.5 rg 1 0 0 1 " + f"{self.largura - self.margem - 40:.2f} 24".encode()
            + b" Tm (pag. " + str(self.numero).encode() + b") Tj ET\n"
        )


class _PaginaCheia(Exception):
    pass


def pdf_relatorio(ctx: dict, preview: dict | None = None) -> bytes:
    """Gera um PDF 1.4 mínimo, imprimível, com texto e preview vetorial."""
    paginas: list[_PaginaPDF] = []
    estado = {"pagina": _PaginaPDF()}
    paginas.append(estado["pagina"])

    def nova_pagina():
        novo = _PaginaPDF()
        paginas.append(novo)
        estado["pagina"] = novo
        return novo

    def texto(valor, tamanho: float = 10.0, negrito: bool = False,
              cor=(0.1, 0.1, 0.1), espaco_antes: float = 0.0):
        """Escreve texto paginando linha a linha (nunca descarta o resto)."""
        largura = estado["pagina"].largura - 2 * estado["pagina"].margem
        linhas = _linhas_pdf(str(valor), largura, tamanho)
        for i, linha in enumerate(linhas):
            while True:
                try:
                    estado["pagina"].texto(linha, tamanho, negrito, cor,
                                           espaco_antes if i == 0 else 0.0)
                    break
                except _PaginaCheia:
                    nova_pagina()

    pg0 = paginas[0]
    pg0.texto(ctx.get("titulo") or "Relatório de preparação", 18.0, True, (0.12, 0.24, 0.42))
    pg0.texto(ctx.get("subtitulo") or "", 10.0, False, (0.35, 0.37, 0.4))
    pg0.texto(f"Gerado em {ctx.get('gerado_em') or ''} · Preparar 3MF {ctx.get('versao_app') or ''}", 8.5, False, (0.4, 0.42, 0.45))
    pg0.regra()

    def secao(titulo, linhas, tamanho=9.5):
        texto(titulo, 13.0, True, (0.12, 0.24, 0.42), espaco_antes=8.0)
        for linha in linhas:
            largura = estado["pagina"].largura - 2 * estado["pagina"].margem
            for ln in _linhas_pdf(str(linha), largura, tamanho):
                while True:
                    try:
                        estado["pagina"].texto(ln, tamanho)
                        break
                    except _PaginaCheia:
                        nova_pagina()
                        estado["pagina"].texto(f"{titulo} (continuação)", 13.0, True,
                                               (0.12, 0.24, 0.42), espaco_antes=8.0)
        estado["pagina"].regra()

    if ctx.get("identificacao"):
        secao("Identificação", [f"{k}: {v}" for k, v in ctx["identificacao"]])
    if ctx.get("parametros"):
        secao("Parâmetros", [f"{k}: {v}" for k, v in ctx["parametros"]])
    if ctx.get("perfis"):
        secao("Perfis", [f"{k}: {v}" for k, v in ctx["perfis"]])
    if ctx.get("alteracoes"):
        linhas_alt = []
        for a in ctx["alteracoes"]:
            unidade = (" " + str(a.get("unidade") or "")).rstrip()
            de = a.get("resumo_de") or a.get("de", "—")
            para = a.get("resumo_para") or a.get("para", "—")
            if a.get("tabela_interna"):
                de = a.get("chave") or "tabela interna"
                para = a.get("resumo_para") or "tabela interna do perfil oficial"
            linhas_alt.append(f"{a.get('chave')}: {de} → {para}{unidade} · Origem: {a.get('origem')}")
            if a.get("o_que"):
                linhas_alt.append(f"   O que muda: {a['o_que']}")
            if a.get("porque"):
                linhas_alt.append(f"   Porquê: {a['porque']}")
            if a.get("compromisso"):
                linhas_alt.append(f"   O que esperar: {a['compromisso']}")
        secao("Alterações e explicações", linhas_alt, 8.8)
    if ctx.get("cortes"):
        linhas = []
        for c in ctx["cortes"]:
            linhas.append(
                f"Corte {c.get('indice')} · eixo {c.get('eixo')} · posição absoluta {c.get('posicao_absoluta_mm')} mm"
                f" · normal {c.get('normal')} · conectores {c.get('tipo_conector') or 'nenhum'}"
                f" · aplicado={bool(c.get('aplicados'))}"
            )
        secao("Planos de corte e conectores", linhas)
    if preview:
        def desenhar_pg():
            pg = estado["pagina"]
            pg.texto("Pré-visualização 3D", 13.0, True, (0.12, 0.24, 0.42), espaco_antes=8.0)
            pg.poligonos(preview)
            legenda = " · ".join(f"Parte {p['indice']} ({p.get('papel_conectores') or 'sem conectores'})"
                                 for p in preview.get("partes") or [])
            pg.texto(legenda, 8.5, False, (0.35, 0.37, 0.4))
            pg.regra()
        try:
            desenhar_pg()
        except _PaginaCheia:
            nova_pagina()
            try:
                desenhar_pg()
            except _PaginaCheia as e:
                raise ErroPreparacao(
                    "relatorio-invalido",
                    "A pré-visualização 3D não cabe numa página do relatório; o PDF não foi gerado truncado.",
                ) from e
    if ctx.get("partes"):
        linhas = []
        for p in ctx["partes"]:
            dims = p.get("dimensoes_mm") or {}
            linhas.append(
                f"Parte {p.get('indice')} · {dims.get('x', '—')} × {dims.get('y', '—')} × {dims.get('z', '—')} mm"
                f" · {p.get('volume_mm3', '—')} mm³ · {p.get('papel') or p.get('papel_conectores') or 'sem conectores'}"
                f" · validação: {'OK' if p.get('validado') else 'pendente/falhou'}"
                f" · tempo {p.get('tempo_s') or '—'} · material {p.get('material_g') or '—'} g"
            )
            if p.get("arquivo_3mf"):
                linhas.append(f"   ficheiro: {p['arquivo_3mf']}")
        secao("Partes", linhas)
    if ctx.get("hashes"):
        secao("Hashes SHA-256", [f"{k}: {v}" for k, v in ctx["hashes"]], 7.6)
    if ctx.get("avisos"):
        secao("Avisos e limitações", [f"— {a}" for a in ctx["avisos"]])
    glossario_pdf = ctx.get("glossario") if isinstance(ctx.get("glossario"), list) else []
    if glossario_pdf:
        linhas_gl = []
        for g in glossario_pdf:
            if not isinstance(g, dict):
                continue
            nome = str(g.get("nome") or "").strip()
            definicao = str(g.get("definicao") or "").strip()
            if nome and definicao:
                linhas_gl.append(f"{nome}: {definicao}")
        if linhas_gl:
            secao("Glossário de termos usados", linhas_gl, 8.8)
    if ctx.get("checklist"):
        titulo_checklist = "Checklist de impressão (marcar à mão)"
        texto(titulo_checklist, 13.0, True, (0.12, 0.24, 0.42), espaco_antes=8.0)
        for item in ctx["checklist"]:
            while True:
                try:
                    estado["pagina"].checkbox(str(item))
                    break
                except _PaginaCheia:
                    nova_pagina()
                    estado["pagina"].texto("Checklist de impressão (continuação)", 13.0, True,
                                           (0.12, 0.24, 0.42), espaco_antes=8.0)
        estado["pagina"].regra()

    # garante que existe pelo menos uma página e fecha as páginas
    for i, pg in enumerate(paginas, 1):
        pg.numero = i
        pg.rodape_final()

    # objetos PDF
    objetos: list[bytes] = []

    def add(obj: bytes) -> int:
        objetos.append(obj)
        return len(objetos)

    # reservar ids 1 (catalog), 2 (pages), 3 e 4 (fontes)
    objetos.extend([b"", b"", b"", b""])

    def fontes(nome: str, base: str) -> int:
        return add(
            f"<< /Type /Font /Subtype /Type1 /BaseFont /{base} /Encoding /WinAnsiEncoding >>".encode()
        )

    f1 = fontes("F1", "Helvetica")
    f2 = fontes("F2", "Helvetica-Bold")
    kids = []
    for pg in paginas:
        conteudo = b"".join(pg.partes)
        cid = add(b"<< /Length " + str(len(conteudo)).encode() + b" >>\nstream\n" + conteudo + b"\nendstream")
        pid = add(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {pg.largura:.2f} {pg.altura:.2f}] "
            f"/Resources << /Font << /F1 {f1} 0 R /F2 {f2} 0 R >> >> /Contents {cid} 0 R >>".encode()
        )
        kids.append(pid)
    objetos[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objetos[1] = (
        f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] /Count {len(kids)} >>".encode()
    )
    objetos[2] = (
        f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>".encode()
    )
    objetos[3] = (
        f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>".encode()
    )
    saida = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for i, obj in enumerate(objetos, 1):
        offsets.append(len(saida))
        saida += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(saida)
    saida += f"xref\n0 {len(objetos) + 1}\n".encode()
    saida += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        saida += f"{off:010d} 00000 n \n".encode()
    saida += (
        f"trailer\n<< /Size {len(objetos) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(saida)


def html_relatorio(ctx: dict, preview: dict | None = None) -> str:
    """HTML autónomo, legível no ecrã e imprimível (A4) para PDF."""
    def linhas_tabela(pares):
        return "".join(
            f"<tr><th>{_esc_html(str(k))}</th><td>{_esc_html(str(v))}</td></tr>"
            for k, v in (pares or [])
        )

    svg = svg_de_preview(preview) if preview else ""
    partes_html = ""
    if ctx.get("partes"):
        linhas = []
        for p in ctx["partes"]:
            dims = p.get("dimensoes_mm") or {}
            linhas.append(
                "<tr>"
                f"<td>Parte {_esc_html(str(p.get('indice')))}</td>"
                f"<td>{_esc_html(str(p.get('papel') or p.get('papel_conectores') or 'sem conectores'))}</td>"
                f"<td class='num'>{_esc_html(str(dims.get('x', '—')))} × {_esc_html(str(dims.get('y', '—')))} × {_esc_html(str(dims.get('z', '—')))}</td>"
                f"<td class='num'>{_esc_html(str(p.get('volume_mm3', '—')))}</td>"
                f"<td>{'OK' if p.get('validado') else 'pendente/falhou'}</td>"
                f"<td>{_esc_html(str(p.get('tempo_s') or '—'))} / {_esc_html(str(p.get('material_g') or '—'))} g</td>"
                "</tr>"
            )
        partes_html = (
            "<h2>Partes</h2><table><thead><tr><th>Parte</th><th>Conectores</th>"
            "<th>Dimensões (mm)</th><th>Volume (mm³)</th><th>Validação</th><th>Tempo / material</th></tr></thead>"
            f"<tbody>{''.join(linhas)}</tbody></table>"
        )
    cortes_html = ""
    if ctx.get("cortes"):
        linhas = []
        for c in ctx["cortes"]:
            linhas.append(
                "<tr>"
                f"<td>{_esc_html(str(c.get('indice')))}</td><td>{_esc_html(str(c.get('eixo')))}</td>"
                f"<td class='num'>{_esc_html(str(c.get('posicao_absoluta_mm')))}</td>"
                f"<td>{_esc_html(str(c.get('normal')))}</td>"
                f"<td>{_esc_html(str(c.get('tipo_conector') or 'nenhum'))}</td>"
                f"<td>{'sim' if c.get('aplicados') else 'não'}</td>"
                "</tr>"
            )
        cortes_html = (
            "<h2>Planos de corte e conectores</h2><table><thead><tr><th>Corte</th><th>Eixo</th>"
            "<th>Posição absoluta (mm)</th><th>Normal</th><th>Conector</th><th>Aplicado</th></tr></thead>"
            f"<tbody>{''.join(linhas)}</tbody></table>"
        )
    alteracoes_html = ""
    if ctx.get("alteracoes"):
        linhas_alt = []
        for a in ctx["alteracoes"]:
            unidade = (" " + str(a.get("unidade") or "")).rstrip()
            o_que = a.get("o_que") or ""
            porque = a.get("porque") or ""
            compromisso = a.get("compromisso") or ""
            resum_de = str(a.get("resumo_de") or a.get("de", "—"))
            resum_para = str(a.get("resumo_para") or a.get("para", "—"))
            valor_html = (
                f"<td>{_esc_html(resum_de)} → {_esc_html(resum_para)}{_esc_html(unidade)}"
                + (f"<details class='valor-completo'><summary>Ver valor completo</summary>"
                   f"<pre class='valor-bruto'>{_esc_html(str(a.get('completo_de') or a.get('de', '—')))} → "
                   f"{_esc_html(str(a.get('completo_para') or a.get('para', '—')))}</pre></details>"
                   if a.get("valor_longo") else "")
                + "</td>"
            )
            linhas_alt.append(
                "<tr>"
                f"<td><strong>{_esc_html(str(a.get('chave') or '—'))}</strong></td>"
                + valor_html
                + f"<td>{_esc_html(str(a.get('origem') or ''))}</td>"
                + f"<td>{_esc_html(o_que)}"
                + (f"<div class='ajuda'>Porquê: {_esc_html(porque)}</div>" if porque else "")
                + (f"<div class='ajuda'>O que esperar: {_esc_html(compromisso)}</div>" if compromisso else "")
                + "</td></tr>"
            )
        alteracoes_html = (
            "<h2>Alterações e explicações</h2><table><thead><tr><th>Definição</th>"
            "<th>Valor</th><th>Origem</th><th>Explicação</th></tr></thead>"
            f"<tbody>{''.join(linhas_alt)}</tbody></table>"
        )
    glossario_html = ""
    gl_html = ctx.get("glossario") if isinstance(ctx.get("glossario"), list) else []
    if gl_html:
        itens = []
        for g in gl_html:
            if not isinstance(g, dict):
                continue
            nome = str(g.get("nome") or "").strip()
            definicao = str(g.get("definicao") or "").strip()
            if nome and definicao:
                itens.append(
                    "<dt>" + _esc_html(nome) + "</dt><dd>" + _esc_html(definicao) + "</dd>"
                )
        if itens:
            glossario_html = (
                "<details class='glossario'><summary><h2 style='display:inline'>Glossário de termos usados</h2></summary>"
                "<p class='ajuda' style='font-size:12px;color:#5b6570'>Explicações curtas dos termos que aparecem neste relatório.</p>"
                "<dl>" + "".join(itens) + "</dl></details>"
            )
    checklist = "".join(f"<li class='check'><span class='caixa'></span>{_esc_html(str(i))}</li>" for i in ctx.get("checklist") or [])
    avisos = "".join(f"<li>{_esc_html(str(a))}</li>" for a in ctx.get("avisos") or [])
    return "".join([
        "<!doctype html><html lang='pt'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>{_esc_html(ctx.get('titulo') or 'Relatório de preparação')}</title>",
        "<style>",
        "body{font-family:Segoe UI,Arial,sans-serif;color:#1f2937;margin:0;background:#eef1f5;}",
        ".folha{max-width:900px;margin:24px auto;background:#fff;padding:32px 38px;box-shadow:0 2px 12px rgba(0,0,0,.08);}",
        "h1{font-size:24px;color:#1e3a5f;margin:0 0 4px;}h2{font-size:16px;color:#1e3a5f;border-bottom:1px solid #d8dee6;padding-bottom:4px;margin-top:26px;}",
        ".sub{color:#5b6570;font-size:12px;margin-bottom:14px;}",
        "table{border-collapse:collapse;width:100%;font-size:12px;margin:8px 0 4px;page-break-inside:avoid;}",
        "th,td{border:1px solid #d8dee6;padding:5px 7px;text-align:left;vertical-align:top;}th{background:#f3f6fa;width:30%;}",
        "td.num{text-align:right;white-space:nowrap;}",
        "ul{margin:6px 0 0 18px;padding:0;font-size:12px;}li{margin:3px 0;}",
        ".check{list-style:none;margin-left:-14px;}.caixa{display:inline-block;width:11px;height:11px;border:1.3px solid #374151;margin-right:8px;vertical-align:-1px;}",
        ".valor-completo{margin-top:4px;font-size:11px;} .valor-completo summary{cursor:pointer;color:#1e3a5f;} .valor-bruto{white-space:pre-wrap;word-break:break-word;max-height:160px;overflow:auto;background:#f3f6fa;padding:6px;border-radius:4px;font-size:10px;margin:4px 0 0;}",
        ".hash{font-family:Consolas,monospace;font-size:10px;word-break:break-all;}",
        ".preview{background:#f7f9fc;border:1px solid #d8dee6;border-radius:6px;padding:8px;text-align:center;page-break-inside:avoid;}",
        ".preview svg{max-width:100%;height:auto;}",
        ".nota{background:#fff7e6;border-left:4px solid #e0a800;padding:8px 12px;font-size:12px;margin-top:10px;}",
        ".glossario{margin-top:18px;font-size:12px;}.glossario summary{cursor:pointer;}.glossario dl{margin:6px 0 0;}.glossario dt{font-weight:600;margin-top:6px;}.glossario dd{margin:1px 0 0;color:#4b5563;}",
        ".no-print{max-width:900px;margin:16px auto 0;text-align:right;}",
        ".no-print button{padding:8px 14px;font-size:13px;cursor:pointer;}",
        "@media print{body{background:#fff;}.folha{box-shadow:none;margin:0;max-width:none;padding:10mm 12mm;}.no-print{display:none;}}",
        "@page{size:A4;margin:12mm;}",
        "</style></head><body>",
        "<div class='no-print'><button onclick='window.print()'>Imprimir / Guardar como PDF</button></div>",
        "<div class='folha'>",
        f"<h1>{_esc_html(ctx.get('titulo') or 'Relatório de preparação')}</h1>",
        f"<div class='sub'>{_esc_html(ctx.get('subtitulo') or '')} · Gerado em {_esc_html(ctx.get('gerado_em') or '')} · Preparar 3MF {_esc_html(ctx.get('versao_app') or '')}</div>",
        "<h2>Identificação</h2><table>", linhas_tabela(ctx.get("identificacao")), "</table>",
        "<h2>Parâmetros</h2><table>", linhas_tabela(ctx.get("parametros")), "</table>",
        "<h2>Perfis</h2><table>", linhas_tabela(ctx.get("perfis")), "</table>",
        cortes_html,
        alteracoes_html,
        (f"<h2>Pré-visualização 3D</h2><div class='preview'>{svg}</div>" if svg else ""),
        partes_html,
        "<h2>Hashes SHA-256</h2><table>",
        "".join(
            f"<tr><th>{_esc_html(str(k))}</th><td class='hash'>{_esc_html(str(v))}</td></tr>"
            for k, v in (ctx.get("hashes") or [])
        ),
        "</table>",
        ("<h2>Avisos e limitações</h2><ul>" + avisos + "</ul>" if avisos else ""),
        glossario_html,
        "<h2>Checklist de impressão (marcar à mão)</h2><ul>" + checklist + "</ul>",
        "<div class='nota'>Este relatório é uma preparação local. A aplicação nunca imprime nem envia para a impressora; "
        "o ficheiro original não é alterado e os perfis dos slicers nunca são escritos. Confirma a orientação, os "
        "suportes, a primeira camada e o encaixe físico antes de imprimir a peça final.</div>",
        "</div></body></html>",
    ])


def renderizar_relatorio(ctx: dict, preview: dict | None, formato: str, nome_base: str):
    """Renderiza o relatório em PDF ou HTML (omissão) e devolve (corpo, tipo, nome)."""
    if str(formato).lower() == "pdf":
        return pdf_relatorio(ctx, preview), "application/pdf", f"{nome_base}.pdf"
    return html_relatorio(ctx, preview), "text/html; charset=utf-8", f"{nome_base}.html"


def agora_iso() -> str:
    return datetime.now(timezone.utc).astimezone().replace(microsecond=0).isoformat()
