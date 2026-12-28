(function (root) {
  'use strict';

  function lerNumero(valor) {
    if (typeof valor === 'number') return Number.isFinite(valor) ? valor : null;
    const texto = String(valor === null || valor === undefined ? '' : valor).trim();
    if (texto === '') return null;
    const numero = Number(texto.replace(',', '.'));
    return Number.isFinite(numero) ? numero : null;
  }

  function validarNumero(valor, opcoes) {
    const o = opcoes || {};
    const rotulo = String(o.rotulo || 'valor');
    const numero = lerNumero(valor);
    if (numero === null) {
      return { ok: false, valor: null, erro: `Indica um valor numérico válido para ${rotulo}.` };
    }
    if (o.inteiro && !Number.isInteger(numero)) {
      return { ok: false, valor: numero, erro: `${rotulo} tem de ser um número inteiro.` };
    }
    if (Number.isFinite(o.min) && numero < o.min) {
      return { ok: false, valor: numero, erro: `${rotulo} tem de ser no mínimo ${o.min}.` };
    }
    if (Number.isFinite(o.max) && numero > o.max) {
      return { ok: false, valor: numero, erro: `${rotulo} tem de ser no máximo ${o.max}.` };
    }
    return { ok: true, valor: numero, erro: null };
  }

  function validarConectores(dados, bicoMm) {
    const d = dados || {};
    if (!d.ativo) return { ok: true, valores: { ativo: false }, erro: null };
    const bico = lerNumero(bicoMm);
    const minimoProfundidade = Math.max(0.8, 2 * (bico === null ? 0.4 : bico));
    const campos = [
      ['numero', 'O número de conectores', { min: 1, max: 8, inteiro: true }],
      ['diametro_mm', 'O diâmetro do conector', { min: 1, max: 30 }],
      ['folga_mm', 'A folga radial', { min: 0, max: 1 }],
      ['profundidade_mm', 'A profundidade do conector', { min: minimoProfundidade, max: 100 }],
      ['angulo_graus', 'O ângulo da cauda de andorinha', { min: 0, max: 35 }],
      ['comprimento_mm', 'O comprimento do conector', { min: 1, max: 100 }],
      ['espessura_mm', 'A espessura do encaixe em L', { min: 0.5, max: 50 }],
    ];
    const valores = { ativo: true, tipo: d.tipo || 'pino' };
    for (const [campo, rotulo, limites] of campos) {
      const r = validarNumero(d[campo], { rotulo, ...limites });
      if (!r.ok) return { ok: false, valores: null, erro: r.erro };
      valores[campo] = r.valor;
    }
    if (valores.tipo === 'encaixe_L') {
      const minimoL = Math.max(minimoProfundidade, valores.espessura_mm + valores.folga_mm + 0.4);
      if (valores.profundidade_mm < minimoL) {
        return {
          ok: false, valores: null,
          erro: `A profundidade do conector tem de ser no mínimo ${Number(minimoL.toFixed(3))} para o encaixe em L.`,
        };
      }
      if (valores.espessura_mm >= valores.comprimento_mm) {
        return { ok: false, valores: null, erro: 'No encaixe em L, a espessura tem de ser menor que o comprimento.' };
      }
    }
    const rot = String(d.rotacao_graus === null || d.rotacao_graus === undefined ? '' : d.rotacao_graus).trim();
    if (rot !== '') {
      const r = validarNumero(rot, { rotulo: 'a rotação', min: -180, max: 180 });
      if (!r.ok) return { ok: false, valores: null, erro: r.erro };
      valores.rotacao_graus = r.valor;
    }
    return { ok: true, valores, erro: null };
  }

  const api = { lerNumero, validarNumero, validarConectores };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Preparar3MFDivisaoNumeros = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
