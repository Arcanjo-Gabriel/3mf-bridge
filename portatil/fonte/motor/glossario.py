"""Glossário educativo local (PT/EN/FR) para iniciantes em impressão 3D.

Cada termo tem nome e definição curta (1 a 2 frases simples + efeito prático)
nas três línguas. É usado na janela de Revisão (recolhido por omissão) e nos
relatórios HTML (recolhido) e PDF (só termos relevantes, compacto). Tudo é
local: não há bibliotecas externas nem chamadas de rede.
"""

from __future__ import annotations

import json
import re
from typing import Any

TERMOS: list[dict[str, Any]] = [
    {
        "id": "altura_camada",
        "pt": {"nome": "Altura de camada",
               "definicao": "Espessura de cada camada de plástico. Camadas mais finas dão mais detalhe, mas demoram mais tempo a imprimir."},
        "en": {"nome": "Layer height",
               "definicao": "Thickness of each plastic layer. Thinner layers give more detail but take longer to print."},
        "fr": {"nome": "Hauteur de couche",
               "definicao": "Épaisseur de chaque couche de plastique. Des couches plus fines donnent plus de détail, mais prennent plus de temps à imprimer."},
    },
    {
        "id": "paredes_exteriores",
        "pt": {"nome": "Paredes exteriores",
               "definicao": "Contornos de plástico que formam a superfície da peça. Mais paredes tornam a peça mais resistente; menos poupam plástico e tempo."},
        "en": {"nome": "Outer walls",
               "definicao": "Plastic outlines that form the part's surface. More walls make the part stronger; fewer save plastic and time."},
        "fr": {"nome": "Parois extérieures",
               "definicao": "Contours de plastique qui forment la surface de la pièce. Plus de parois rendent la pièce plus solide ; moins économisent plastique et temps."},
    },
    {
        "id": "enchimento",
        "pt": {"nome": "Enchimento",
               "definicao": "Percentagem de plástico no interior da peça. Mais enchimento significa mais resistência e peso; menos significa uma peça mais leve e rápida de imprimir."},
        "en": {"nome": "Infill",
               "definicao": "Percentage of plastic inside the part. More infill means more strength and weight; less means a lighter, faster print."},
        "fr": {"nome": "Remplissage",
               "definicao": "Pourcentage de plastique à l'intérieur de la pièce. Plus de remplissage signifie plus de solidité et de poids ; moins signifie une pièce plus légère et plus rapide à imprimer."},
    },
    {
        "id": "bico",
        "pt": {"nome": "Bico",
               "definicao": "A ponta por onde sai o plástico aquecido. O tamanho do bico muda o detalhe e a velocidade de impressão."},
        "en": {"nome": "Nozzle",
               "definicao": "The tip where hot plastic comes out. The nozzle size changes detail and print speed."},
        "fr": {"nome": "Buse",
               "definicao": "La pointe par où sort le plastique chauffé. La taille de la buse change le détail et la vitesse d'impression."},
    },
    {
        "id": "brim",
        "pt": {"nome": "Brim (aba de aderência)",
               "definicao": "Anel extra de plástico à volta da base da peça. Ajuda a peça a agarrar-se à mesa e a não descolar durante a impressão."},
        "en": {"nome": "Brim",
               "definicao": "An extra ring of plastic around the part's base. It helps the part stick to the bed and not peel off during printing."},
        "fr": {"nome": "Brim (jupe d'adhérence)",
               "definicao": "Anneau supplémentaire de plastique autour de la base de la pièce. Il aide la pièce à adhérer au plateau et à ne pas se décoller pendant l'impression."},
    },
    {
        "id": "suportes",
        "pt": {"nome": "Suportes",
               "definicao": "Estruturas temporárias de plástico por baixo de partes que ficam no ar. Seguram o que ainda não tem base e são retiradas no fim."},
        "en": {"nome": "Supports",
               "definicao": "Temporary plastic structures under parts that hang in the air. They hold what has no base yet and are removed at the end."},
        "fr": {"nome": "Supports",
               "definicao": "Structures temporaires en plastique sous les parties en l'air. Elles soutiennent ce qui n'a pas encore de base et sont retirées à la fin."},
    },
    {
        "id": "saliencia",
        "pt": {"nome": "Saliência (overhang)",
               "definicao": "Parte da peça que avança sem apoio por baixo. Saliências grandes precisam de suportes ou de uma orientação diferente."},
        "en": {"nome": "Overhang",
               "definicao": "Part of the part that sticks out with no support underneath. Large overhangs need supports or a different orientation."},
        "fr": {"nome": "Surplomb (overhang)",
               "definicao": "Partie de la pièce qui avance sans support en dessous. Les grands surplombs ont besoin de supports ou d'une autre orientation."},
    },
    {
        "id": "malha_aberta",
        "pt": {"nome": "Malha aberta / não manifold",
               "definicao": "A superfície da peça tem buracos ou faces mal ligadas. Pode gerar um ficheiro inválido no programa de fatiamento ou uma peça com falhas."},
        "en": {"nome": "Open mesh / non-manifold",
               "definicao": "The part's surface has holes or badly connected faces. This can create an invalid file in the slicing program or a part with defects."},
        "fr": {"nome": "Maillage ouvert / non-manifold",
               "definicao": "La surface de la pièce a des trous ou des faces mal reliées. Cela peut produire un fichier invalide dans le programme de découpage ou une pièce avec des défauts."},
    },
    {
        "id": "parede_fina",
        "pt": {"nome": "Parede fina",
               "definicao": "Zona da peça mais estreita do que o bico consegue desenhar com segurança. Pode ficar frágil ou desaparecer na impressão."},
        "en": {"nome": "Thin wall",
               "definicao": "A part area narrower than the nozzle can safely draw. It can end up fragile or missing in the print."},
        "fr": {"nome": "Paroi fine",
               "definicao": "Zone de la pièce plus étroite que ce que la buse peut dessiner sûrement. Elle peut devenir fragile ou disparaître à l'impression."},
    },
    {
        "id": "modo_vaso",
        "pt": {"nome": "Modo vaso (espiral)",
               "definicao": "Imprime a peça como uma única parede contínua, sem enchimento. Serve para vasos e recipientes leves; a peça fica frágil."},
        "en": {"nome": "Vase mode (spiral)",
               "definicao": "Prints the part as a single continuous wall with no infill. Good for light vases and containers; the part ends up fragile."},
        "fr": {"nome": "Mode vase (spirale)",
               "definicao": "Imprime la pièce comme une seule paroi continue, sans remplissage. Convient aux vases et récipients légers ; la pièce devient fragile."},
    },
    {
        "id": "gcode_personalizado",
        "pt": {"nome": "G-code personalizado",
               "definicao": "Comandos extra escritos para uma marca ou impressora específica. Podem provocar pausas ou movimentos estranhos na impressora de destino."},
        "en": {"nome": "Custom G-code",
               "definicao": "Extra commands written for a specific brand or printer. They can cause strange pauses or movements on the destination printer."},
        "fr": {"nome": "G-code personnalisé",
               "definicao": "Commandes supplémentaires écrites pour une marque ou une imprimante précise. Elles peuvent provoquer des pauses ou des mouvements étranges sur l'imprimante de destination."},
    },
    {
        "id": "modificador",
        "pt": {"nome": "Modificador",
               "definicao": "Objeto extra no 3MF que muda as definições só numa zona da peça (por exemplo, mais paredes). É preservado e não deve ser removido sem revisão."},
        "en": {"nome": "Modifier",
               "definicao": "An extra object in the 3MF that changes settings in only one area of the part (for example, more walls). It is preserved and should not be removed without review."},
        "fr": {"nome": "Modificateur",
               "definicao": "Objet supplémentaire dans le 3MF qui modifie les réglages dans une seule zone de la pièce (par exemple, plus de parois). Il est conservé et ne doit pas être supprimé sans vérification."},
    },
    {
        "id": "diferenca_cor",
        "pt": {"nome": "Diferença de cor (ΔE00)",
               "definicao": "Mede quanto duas cores são diferentes. Valores baixos indicam cores parecidas; o programa usa-a para aproximar a cor do fiel ao slot."},
        "en": {"nome": "Colour difference (ΔE00)",
               "definicao": "Measures how different two colours are. Low values mean similar colours; the program uses it to match the spool colour to the slot."},
        "fr": {"nome": "Différence de couleur (ΔE00)",
               "definicao": "Mesure à quel point deux couleurs sont différentes. Des valeurs faibles indiquent des couleurs proches ; le programme l'utilise pour rapprocher la couleur de la bobine de l'emplacement."},
    },
    {
        "id": "purga",
        "pt": {"nome": "Purga / torre de purga",
               "definicao": "Plástico extra que o programa de fatiamento imprime para limpar a cor anterior quando troca de filamento. Evita misturar cores entre camadas."},
        "en": {"nome": "Purge / purge tower",
               "definicao": "Extra plastic the slicing program prints to clean the previous colour when changing filament. It avoids mixing colours between layers."},
        "fr": {"nome": "Purge / tour de purge",
               "definicao": "Plastique supplémentaire que le programme de découpage imprime pour nettoyer la couleur précédente lors d'un changement de filament. Cela évite de mélanger les couleurs entre les couches."},
    },
]

_IDIOMAS = ("pt", "en", "fr")
_NOMES_PT = {t["id"]: t["pt"]["nome"] for t in TERMOS}


def por_id() -> dict[str, dict]:
    return {t["id"]: t for t in TERMOS}


def todos() -> list[dict]:
    """Lista dos termos com nome/definição na língua pedida (PT por omissão)."""
    return [dict(t) for t in TERMOS]


def lista_idioma(idioma: str = "pt") -> list[dict]:
    idioma = idioma if idioma in _IDIOMAS else "pt"
    return [{"id": t["id"], "nome": t[idioma]["nome"], "definicao": t[idioma]["definicao"]} for t in TERMOS]


def termos_para_idiomas_js() -> dict[str, dict[str, str]]:
    """Mapa PT -> EN e PT -> FR dos nomes e definições (para idiomas.js)."""
    en: dict[str, str] = {}
    fr: dict[str, str] = {}
    for t in TERMOS:
        for campo in ("nome", "definicao"):
            pt = t["pt"][campo]
            en[pt] = t["en"][campo]
            fr[pt] = t["fr"][campo]
    return {"en": en, "fr": fr}


def _texto_plano(plano: dict) -> str:
    partes: list[str] = []

    def juntar(v):
        if isinstance(v, str):
            partes.append(v)
        elif isinstance(v, (int, float)):
            partes.append(str(v))
        elif isinstance(v, dict):
            for k, x in v.items():
                partes.append(str(k))
                juntar(x)
        elif isinstance(v, list):
            for x in v:
                juntar(x)

    op = plano.get("opcoes") if isinstance(plano.get("opcoes"), dict) else {}
    juntar(op.get("bico_mm"))
    juntar(op.get("objetivo"))
    juntar(plano.get("avisos"))
    diff = plano.get("diff") if isinstance(plano.get("diff"), dict) else {}
    for chave in ("alteracoes", "removidas", "adicionadas", "mantidas"):
        juntar(diff.get(chave))
    juntar(plano.get("mapeamento_filamentos"))
    juntar(plano.get("receita"))
    juntar(plano.get("cabimento"))
    juntar(plano.get("gcode_estrangeiro"))
    juntar(plano.get("gcode_personalizado"))
    juntar(plano.get("referencias"))
    juntar(plano.get("arquivo_nome"))
    return " ".join(partes)


def _chaves_diff(plano: dict) -> set[str]:
    chaves: set[str] = set()
    diff = plano.get("diff") if isinstance(plano.get("diff"), dict) else {}
    for grupo in ("alteracoes", "removidas", "adicionadas"):
        for item in diff.get(grupo) or []:
            if isinstance(item, dict) and item.get("chave"):
                chaves.add(str(item["chave"]))
    return chaves


def termos_relevantes_para_plano(plano: dict | None) -> list[dict]:
    """Termos que aparecem no plano/revisão/relatório (PT). Inclui sempre o bico."""
    plano = plano if isinstance(plano, dict) else {}
    texto = _texto_plano(plano).casefold()
    chaves = _chaves_diff(plano)
    analise = plano.get("analise") if isinstance(plano.get("analise"), dict) else {}
    medicoes = analise.get("medicoes") if isinstance(analise.get("medicoes"), dict) else {}
    gcode = analise.get("gcode_personalizado") if isinstance(analise.get("gcode_personalizado"), dict) else {}
    gcode_est = plano.get("gcode_estrangeiro") if isinstance(plano.get("gcode_estrangeiro"), dict) else {}
    mapeamento = plano.get("mapeamento_filamentos") if isinstance(plano.get("mapeamento_filamentos"), list) else []
    sinal: dict[str, bool] = {
        "altura_camada": "layer_height" in chaves or "altura de camada" in texto,
        "paredes_exteriores": "wall_loops" in chaves or "paredes exteriores" in texto or "nº de paredes" in texto or "numero de paredes" in texto,
        "enchimento": "sparse_infill_density" in chaves or "enchimento" in texto,
        "bico": True,
        "brim": "brim_width" in chaves or "brim_type" in chaves or "brim" in texto,
        "suportes": "enable_support" in chaves or "support_type" in chaves or "suporte" in texto,
        "saliencia": "saliência" in texto or "saliências" in texto or "overhang" in texto
        or (isinstance(medicoes.get("saliencias"), dict) and float(medicoes["saliencias"].get("percentagem_superficie") or 0) > 0),
        "malha_aberta": "manifold" in texto or "malha aberta" in texto or "malha não fechada" in texto or "buracos" in texto,
        "parede_fina": "parede fina" in texto or "paredes finas" in texto
        or (isinstance(medicoes.get("paredes_finas"), dict) and bool(medicoes["paredes_finas"].get("disponivel"))),
        "modo_vaso": "spiral_mode" in chaves or "vaso" in texto,
        "gcode_personalizado": bool(gcode.get("presente")) or bool(gcode_est.get("presente")) or "g-code personalizado" in texto or "gcode personalizado" in texto,
        "modificador": "modificador" in texto or "modificadores" in texto,
        "diferenca_cor": bool(mapeamento) or "δe" in texto or "ΔE" in _texto_plano(plano) or "diferença de cor" in texto,
        "purga": "purga" in texto or len([m for m in mapeamento if isinstance(m, dict) and m.get("slot") is not None]) > 1,
    }
    escolhidos = [t for t in TERMOS if sinal.get(t["id"])]
    if len(escolhidos) < 4:
        for tid in ("altura_camada", "paredes_exteriores", "enchimento", "bico", "suportes", "saliencia"):
            t = next(x for x in TERMOS if x["id"] == tid)
            if t not in escolhidos:
                escolhidos.append(t)
    return [{"id": t["id"], "nome": t["pt"]["nome"], "definicao": t["pt"]["definicao"]} for t in escolhidos]


def termos_relevantes_para_texto(texto: str) -> list[dict]:
    """Termos cujo nome aparece no texto (títulos/avisos/explicações do relatório)."""
    low = str(texto or "").casefold()
    achados: list[dict] = []
    for t in TERMOS:
        nomes = [t["pt"]["nome"].casefold()]
        # Aliases curtos habituais nos textos.
        aliases = {
            "altura_camada": ("altura de camada", "layer_height"),
            "paredes_exteriores": ("paredes exteriores", "paredes"),
            "enchimento": ("enchimento", "sparse_infill_density"),
            "bico": ("bico",),
            "brim": ("brim", "aba de aderência"),
            "suportes": ("suporte", "suportes"),
            "saliencia": ("saliência", "saliências", "overhang"),
            "malha_aberta": ("malha aberta", "não manifold", "manifold"),
            "parede_fina": ("parede fina", "paredes finas"),
            "modo_vaso": ("modo vaso", "espiral", "spiral_mode"),
            "gcode_personalizado": ("g-code", "gcode"),
            "modificador": ("modificador", "modificadores"),
            "diferenca_cor": ("diferença de cor", "δe", "delta e", "cor"),
            "purga": ("purga", "torre de purga"),
        }.get(t["id"], ())
        if any(a in low for a in (*nomes, *aliases)):
            achados.append({"id": t["id"], "nome": t["pt"]["nome"], "definicao": t["pt"]["definicao"]})
    return achados


def tem_termos() -> bool:
    return bool(TERMOS)